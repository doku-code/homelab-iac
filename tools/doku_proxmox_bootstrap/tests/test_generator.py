"""doku_proxmox_bootstrap offline: input, answer file, plan, iso stage on a fake container engine. Synthetic data only.

  python3 -m unittest discover -s tools/doku_proxmox_bootstrap/tests
"""
import base64
import contextlib
import copy
import datetime
import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))

import yaml  # noqa: E402

from doku_proxmox_bootstrap import Refused, answer, cli, contracts, deployment_input, iso, plan  # noqa: E402

FIXTURE = json.loads((HERE / "fixtures/deployment-input.json").read_text())
SETTINGS = yaml.safe_load((HERE / "fixtures/settings.yaml").read_text())
PASSWORD = "synthetic-password-0001"
NOW = datetime.datetime(2026, 12, 31, 12, 0, tzinfo=datetime.timezone.utc)


def crypt_alphabet(data, length):
    return base64.b64encode(data, altchars=b"./").decode().replace("=", "")[:length]


class FakeRun:
    """openssl passwd -6 -salt S -stdin: a well-formed, deterministic stand-in (the real one: test_real_openssl)."""
    def __init__(self):
        self.calls = []

    def __call__(self, argv, input=None, capture_output=False, text=False):
        self.calls.append((argv, input))
        assert argv[:4] == ["openssl", "passwd", "-6", "-salt"] and argv[5] == "-stdin", argv
        assert PASSWORD not in " ".join(argv), "the password never in an argument"
        body = crypt_alphabet(hashlib.sha512((argv[4] + input).encode()).digest() * 2, 86)
        return subprocess.CompletedProcess(argv, 0, stdout=f"$6${argv[4]}${body}\n", stderr="")


def fixture(change=None):
    document = copy.deepcopy(FIXTURE)
    if change:
        change(document)
    return document


def checked(document=None):
    return deployment_input.check(document or fixture(), SETTINGS["deployment_profiles"], SETTINGS["iso"]["release"])


def hashed(document):
    return answer.hash_password(PASSWORD, answer.salt(document), run=FakeRun())


def rendered(document=None, profile="single-ext4"):
    document = checked(document)
    return answer.render(document, SETTINGS["deployment_profiles"][profile], hashed(document))


class Input(unittest.TestCase):
    def test_fixture_is_valid(self):
        self.assertEqual(checked()["target"]["name"], "syn-pve-01")

    def test_every_required_key_and_unknown_key(self):
        """The schema's required keys and closed objects, walked from the file: each is enforced."""
        def walk(node, document, path):
            if node.get("type") == "object" or "required" in node:
                for key in node.get("required", []):
                    broken = copy.deepcopy(FIXTURE)
                    holder = resolve(broken, path)
                    if isinstance(holder, dict) and key in holder:
                        del holder[key]
                        with self.assertRaises(Refused, msg=f"{path}.{key}"):
                            checked(broken)
                if node.get("additionalProperties") is False:
                    broken = copy.deepcopy(FIXTURE)
                    holder = resolve(broken, path)
                    if isinstance(holder, dict):
                        holder["unexpected"] = 1
                        with self.assertRaises(Refused, msg=f"{path}: unknown key"):
                            checked(broken)
                for key, child in node.get("properties", {}).items():
                    walk(child, document, path + [key])
            if "items" in node:
                walk(node["items"], document, path + [0])

        def resolve(document, path):
            for part in path:
                try:
                    document = document[part]
                except (KeyError, IndexError, TypeError):
                    return None
            return document
        walk(deployment_input.schema(), FIXTURE, [])

    def test_unsupported_schema_keyword_is_an_error(self):
        with self.assertRaises(ValueError):
            contracts.structure("x", {"type": "string", "format": "uuid"})

    def refused(self, change, words):
        with self.assertRaises(Refused) as caught:
            checked(fixture(change))
        self.assertIn(words, str(caught.exception))

    def test_refusals(self):
        def disk(i, **values):
            return lambda d: d["disks"][i].update(values)
        cases = [
            (lambda d: d["target"].update(lifecycle="active"), "only a planned or staged device"),
            (lambda d: d["target"].update(in_cluster=True), "cluster member"),
            (lambda d: d["target"]["previous"].update(retired=False), "never installed over"),
            (lambda d: d["target"].update(previous=None), "names the identity it replaces"),
            (lambda d: d["target"].update(kind="new"), "a new device has no previous identity"),
            (lambda d: d["target"].update(identity={}), "at least 1 key"),
            (lambda d: d["os"].update(release="9.2-1"), "the pinned ISO is 9.3-1"),
            (lambda d: d.update(profile="mirror-zfs"), "unknown profile"),
            (lambda d: d["network"].update(gateway="198.51.100.1"), "is not another address"),
            (lambda d: d["network"].update(address="192.0.2.0/24"), "not a host address"),
            (lambda d: d["network"]["interfaces"][1].update(mac="02:00:00:00:00:01"), "appears twice"),
            (lambda d: d["network"]["interfaces"][1].update(management=True), "exactly one management interface"),
            (lambda d: d["network"]["interfaces"][0].update(management=False), "exactly one management interface, not 0"),
            (lambda d: d["network"].update(gateway="192.0.2.10"), "is not another address"),
            (lambda d: d["network"].update(address="192.0.2.255/24"), "not a host address"),
            (lambda d: d["network"].update(address="192.0.2.300/24"), "network: "),
            (lambda d: d["network"].update(gateway="192.0.2.01.1"), "network: "),
            (lambda d: d["host"].update(domain=".".join(["a" * 63] * 4)), "longer than 253 characters"),
            (lambda d: d["network"]["interfaces"][1].update(mac="00:00:00:00:00:00"), "is not a unicast card address"),
            (lambda d: d["disks"][1]["signatures"].append({"kind": "lvm2_member", "fingerprint": "cd" * 16}),
             "an excluded disk holds lvm2_member"),
            (lambda d: d["disks"][0]["signatures"].append({"kind": "zfs", "fingerprint": "cd" * 16}), "must be one of"),
            (lambda d: d["ssh_public_keys"].__setitem__(0, "ssh-ed25519 AAAA controller"), "not a public key of its stated type"),
            (lambda d: d["ssh_public_keys"].__setitem__(0, d["ssh_public_keys"][0].replace("ssh-ed25519", "ssh-rsa", 1)),
             "not a public key of its stated type"),
            (lambda d: d["network"]["interfaces"][0].update(mac="03:00:00:00:00:01"), "not a unicast"),
            (lambda d: d["network"]["interfaces"][0].update(mac="02:00:00:00:00:0G"), "does not match"),
            (disk(1, role="target"), "installs on 1 disk(s), the input selects 2"),
            (disk(0, role="excluded", approved_for_destruction=[]), "selects 0"),
            (disk(0, removable=True), "removable disk is never"),
            (disk(0, kind="usb"), "removable disk is never"),
            (disk(0, size_bytes=1000), "the profile needs at least"),
            (disk(0, approved_for_destruction=[FIXTURE["disks"][0]["signatures"][0]["fingerprint"]]),
             "1 signature(s) not approved for destruction (lvm2_member)"),
            (disk(0, approved_for_destruction=["ab" * 16, *FIXTURE["disks"][0]["approved_for_destruction"]]),
             "did not see"),
            (disk(1, approved_for_destruction=[FIXTURE["disks"][1]["signatures"][0]["fingerprint"]]),
             "an excluded disk approves no destruction"),
            (lambda d: d["disks"][1]["udev"].update(ID_SERIAL=d["disks"][0]["udev"]["ID_SERIAL"]),
             "the filter would match both"),
            (lambda d: d["disks"][0]["udev"].update(ID_SERIAL="SYN*"), "does not match"),
            (lambda d: d["disks"][0]["udev"].update(ID_SERIAL="SYN-DISK-0001-part1"), "names a partition"),
            (lambda d: d["discrepancies"].append({"field": "serial", "detail": "differs"}), "resolved in NetBox"),
            (lambda d: d["host"].update(hostname='x"y'), "does not match"),
            (lambda d: d["ssh_public_keys"].append("-----BEGIN OPENSSH " + "PRIVATE KEY-----"), "does not match"),
            (lambda d: d["ssh_public_keys"].__setitem__(0, d["ssh_public_keys"][0] + '"\nx = "y'), "does not match"),
            (lambda d: d["secrets"]["root_password"].update(store="file"), "must be 'phase'"),
            # A final newline is not the end of the value (ECMA-262 $, not Python's).
            (lambda d: d["target"]["identity"].update(system_serial="SYN-SYS-0001\n"), "does not match"),
            (lambda d: d["host"].update(hostname="syn-pve-01\n"), "does not match"),
        ]
        for change, words in cases:
            with self.subTest(words=words):
                self.refused(change, words)

    def test_glob_characters_are_refused_even_past_the_pattern(self):
        document = checked()
        document["disks"][0]["udev"]["ID_SERIAL"] = "SYN[01]"
        self.assertTrue(any("glob character" in e for e in deployment_input.meaning(document, SETTINGS["deployment_profiles"]["single-ext4"])))

    def test_zfs_profile_refuses_an_excluded_pool(self):
        def change(d):
            d["profile"] = "single-zfs"
            d["disks"][1]["signatures"] = [{"kind": "zfs_member", "fingerprint": "cd" * 16}]
        self.refused(change, "an excluded disk holds zfs_member: the installer's new pool")

    def test_ext4_profile_refuses_an_excluded_volume_group_or_raid_member(self):
        """The installer renames an existing `pve` volume group on any disk it can see (Install.pm,
        ask_existing_vg_rename_or_abort): a whole-disk or partition LVM member, or an md RAID member behind which one
        may sit, refuses an ext4 installation; the reason names the rename."""
        for kind in ("lvm2_member", "linux_raid_member", "isw_raid_member", "ddf_raid_member"):
            def change(d, kind=kind):
                d["disks"][1]["signatures"] = [{"kind": "gpt", "fingerprint": "ab" * 16},
                                               {"kind": kind, "fingerprint": "cd" * 16}]
            with self.subTest(kind=kind):
                self.refused(change, f"an excluded disk holds {kind}: the installer's new volume group would meet an "
                                     "existing one, and the automated installer renames an existing volume group pve to "
                                     "pve-OLD-<hex> without asking, writing to this disk")

    def test_xfs_profile_refuses_an_excluded_volume_group_or_raid_member(self):
        """xfs installs on LVM as ext4 does: the same members refused (no xfs profile in the fixtures: ext4's with xfs)."""
        xfs = {**SETTINGS["deployment_profiles"]["single-ext4"], "filesystem": "xfs"}
        for kind in ("lvm2_member", "linux_raid_member", "isw_raid_member", "ddf_raid_member"):
            document = checked()
            document["disks"][1]["signatures"] = [{"kind": kind, "fingerprint": "cd" * 16}]
            with self.subTest(kind=kind):
                errors = deployment_input.meaning(document, xfs)
                self.assertTrue(any(f"an excluded disk holds {kind}: the installer's new volume group" in e
                                    and "pve-OLD-<hex>" in e for e in errors), errors)
        document = checked()
        document["disks"][1]["signatures"] = [{"kind": "zfs_member", "fingerprint": "cd" * 16}]
        self.assertFalse([e for e in deployment_input.meaning(document, xfs) if "excluded disk holds" in e])

    def test_zfs_profile_names_the_pool_rename(self):
        def change(d):
            d["profile"] = "single-zfs"
            d["disks"][1]["signatures"] = [{"kind": "zfs_member", "fingerprint": "cd" * 16}]
        self.refused(change, "renames an existing pool rpool to rpool-OLD-<id> without asking")

    def test_xfs_or_zfs_beside_other_signatures(self):
        """The conflicts are per filesystem: an excluded LVM disk beside a ZFS installation is not refused."""
        def change(d):
            d["profile"] = "single-zfs"
            d["disks"][1]["signatures"] = [{"kind": "lvm2_member", "fingerprint": "cd" * 16},
                                           {"kind": "linux_raid_member", "fingerprint": "ef" * 16}]
        checked(fixture(change))

    def test_refusals_never_repeat_a_secret_value(self):
        private = "-----BEGIN OPENSSH " + "PRIVATE KEY-----"
        typed = "SYN password typed here"
        for change, value in ((lambda d: d["ssh_public_keys"].append(private), private),
                              (lambda d: d["ssh_public_keys"].append("ssh-ed25519 " + "QUJD" * 4 + " " + typed), typed),
                              (lambda d: d["secrets"]["root_password"].update(key=typed), typed),
                              (lambda d: d["secrets"]["root_password"].update(path=typed), typed)):
            with self.subTest(value=value), self.assertRaises(Refused) as caught:
                checked(fixture(change))
            self.assertNotIn(value, str(caught.exception))
            self.assertIn("(value not shown)", str(caught.exception))


class Answer(unittest.TestCase):
    def test_structure_exactly(self):
        document = checked()
        text = rendered(document)
        parsed = tomllib.loads(text)
        self.assertEqual(set(parsed), {"global", "network", "disk-setup", "first-boot"})
        g = parsed["global"]
        self.assertEqual(g["fqdn"], "syn-pve-01.example.test")
        self.assertTrue(g["root-password-hashed"].startswith(f"$6${answer.salt(document)}$"))
        self.assertNotIn("root-password", g)
        self.assertNotIn(PASSWORD, text)
        self.assertEqual(g["root-ssh-keys"], FIXTURE["ssh_public_keys"])
        self.assertEqual((g["reboot-on-error"], g["reboot-mode"]), (False, "power-off"))
        self.assertEqual(parsed["network"], {"source": "from-answer", "cidr": "192.0.2.10/24", "gateway": "192.0.2.1",
                                             "dns": "192.0.2.53", "filter": {"ID_NET_NAME_MAC": "enx020000000001"}})
        disk = parsed["disk-setup"]
        self.assertEqual(disk, {"filesystem": "ext4", "filter": {"ID_SERIAL": "SYN_NVMe_512_SYN-DISK-0001"},
                                "lvm": {"maxvz": 0, "swapsize": 4}})
        self.assertNotIn("disk-list", disk)
        self.assertNotIn("SYN-DISK-0002", text, "the excluded disk is not named")
        self.assertEqual(parsed["first-boot"], {"source": "from-iso", "ordering": "fully-up"})
        self.assertFalse([k for section in parsed.values() for k in section if "_" in k], "kebab-case keys")

    def test_zfs_and_pin_fallback(self):
        def change(d):
            d["profile"] = "single-zfs"
            del d["disks"][0]["udev"]["ID_SERIAL"]
        parsed = tomllib.loads(rendered(fixture(change), "single-zfs"))["disk-setup"]
        self.assertEqual(parsed, {"filesystem": "zfs", "filter": {"ID_SERIAL_SHORT": "SYN-DISK-0001"},
                                  "zfs": {"raid": "raid0", "ashift": 12, "compress": "lz4"}})

    def test_deterministic(self):
        self.assertEqual(rendered(), rendered())
        other = fixture(lambda d: d["target"].update(asset_tag="SYN-ASSET-0002"))
        self.assertNotEqual(answer.salt(fixture()), answer.salt(other), "a salt per host")
        self.assertRegex(answer.salt(fixture()), r"\A[./A-Za-z0-9]{16}\Z")

    def test_hash_refusals(self):
        document = checked()
        profile = SETTINGS["deployment_profiles"]["single-ext4"]
        for bad in ("clear-text", "$6$othersalt$" + "a" * 86, hashed(document)[:-1], ""):
            with self.subTest(bad=bad), self.assertRaises(Refused):
                answer.render(document, profile, bad)
        for password in ("short", "line\nbreak-synthetic-pw"):
            with self.subTest(password=password), self.assertRaises(Refused):
                answer.hash_password(password, answer.salt(document), run=FakeRun())
        failing = lambda *a, **k: subprocess.CompletedProcess(a[0], 1, stdout="", stderr="no")  # noqa: E731
        with self.assertRaises(Refused):
            answer.hash_password(PASSWORD, answer.salt(document), run=failing)

    @unittest.skipUnless(shutil.which("openssl"), "openssl is not installed")
    def test_real_openssl(self):
        document = checked()
        first = answer.hash_password(PASSWORD, answer.salt(document))
        self.assertEqual(first, answer.hash_password(PASSWORD, answer.salt(document)), "same password, same hash")
        self.assertTrue(answer.HASH.fullmatch(first))
        answer.render(document, SETTINGS["deployment_profiles"]["single-ext4"], first)

    def test_quoting_is_refused_not_escaped(self):
        for value in ('a"b', "a\\b", "a\nb", "a\x7fb"):
            with self.subTest(value=value), self.assertRaises(Refused):
                answer.quoted(value)

    def test_profiles(self):
        good = SETTINGS["deployment_profiles"]["single-ext4"]
        cases = [{**good, "disks": 2}, {**good, "filesystem": "btrfs"}, {**good, "zfs": {"raid": "raid0"}},
                 {**good, "lvm": {"bogus": 1}}, {**good, "reboot_mode": "halt"}, {**good, "min_size_bytes": 0},
                 {**SETTINGS["deployment_profiles"]["single-zfs"], "zfs": {"raid": "raid1"}}, {**good, "lvm": {"swapsize": "x y"}},
                 {**good, "first_boot_ordering": "later"}, {**good, "unknown": 1}]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(Refused):
                answer.check_profiles({"p": case})
        answer.check_profiles(SETTINGS["deployment_profiles"])


class Plan(unittest.TestCase):
    def made(self, document=None, text=None, first_boot=b"#!/bin/sh\n", settings=SETTINGS, now=NOW):
        document = checked(document)
        return plan.build(document, text if text is not None else rendered(document), first_boot, settings, now)

    def test_digest_is_stable_and_covers_every_input(self):
        base = self.made()
        self.assertEqual(base["digest"], self.made(now=NOW + datetime.timedelta(hours=3))["digest"], "times excluded")
        other_settings = copy.deepcopy(SETTINGS)
        other_settings["iso"]["sha256"] = "f" * 64
        other_assistant = copy.deepcopy(SETTINGS)
        other_assistant["assistant"]["package_version"] = "9.2.13"
        other_repository = copy.deepcopy(SETTINGS)
        other_repository["assistant"]["repository"] = "http://mirror.example.test/debian/pve"
        other_keyring = copy.deepcopy(SETTINGS)
        other_keyring["assistant"]["keyring_sha256"] = "e" * 64
        other_days = copy.deepcopy(SETTINGS)
        other_days["plan_validity_days"] = 6
        variants = {
            "input": self.made(fixture(lambda d: d["source"]["netbox"].update(last_updated="2027-01-01T00:00:00Z"))),
            "answer": self.made(text=rendered() + "# changed\n"),
            "first boot": self.made(first_boot=b"#!/bin/sh\necho\n"),
            "source iso": self.made(settings=other_settings),
            "assistant": self.made(settings=other_assistant),
            "assistant repository": self.made(settings=other_repository),
            "assistant keyring": self.made(settings=other_keyring),
            "validity": self.made(settings=other_days),
            "disk": self.made(fixture(lambda d: d["disks"][0]["udev"].update(ID_SERIAL="SYN_OTHER"))),
        }
        for name, variant in variants.items():
            with self.subTest(name=name):
                self.assertNotEqual(variant["digest"], base["digest"])
        self.assertEqual(base["bound"]["target_disks"], [{"property": "ID_SERIAL", "value": "SYN_NVMe_512_SYN-DISK-0001"}])
        self.assertEqual(base["valid_until"], "2027-01-07T00:10:00Z", "the observation's time plus 7 days")
        with unittest.mock.patch.object(plan, "assistant_script", lambda *a, **k: "another recipe"):
            self.assertNotEqual(self.made()["digest"], base["digest"], "the container recipe")

    def test_planning_again_never_renews(self):
        first, later = self.made(), self.made(now=NOW + datetime.timedelta(days=5))
        self.assertEqual((first["digest"], first["valid_until"]), (later["digest"], later["valid_until"]))
        cases = [(NOW + datetime.timedelta(days=8), "older than plan_validity_days"),
                 (datetime.datetime(2026, 12, 30, 23, 0, tzinfo=datetime.timezone.utc), "after now")]
        for when, words in cases:
            with self.subTest(words=words), self.assertRaises(Refused) as caught:
                self.made(now=when)
            self.assertIn(words, str(caught.exception))
        for collected in ("9999-12-31T23:59:59Z", "0001-01-01T00:00:00+01:00"):
            change = lambda d, c=collected: d["source"]["observation"].update(collected=c)  # noqa: E731
            with self.subTest(collected=collected), self.assertRaises(Refused) as caught:
                self.made(fixture(change))
            self.assertIn("not a usable time", str(caught.exception))
        for days in (0, 31, True, "7"):
            settings = {**SETTINGS, "plan_validity_days": days}
            with self.subTest(days=days), self.assertRaises(Refused):
                self.made(settings=settings)

    def test_verify(self):
        saved = self.made()
        plan.verify(copy.deepcopy(saved), saved, now=NOW)
        tampered = copy.deepcopy(saved)
        tampered["bound"]["target_disks"][0]["value"] = "SYN_OTHER"
        extended = copy.deepcopy(saved)
        extended["valid_until"] = "2099-01-01T00:00:00Z"
        changed = self.made(text=rendered() + "# changed\n")
        cases = [(tampered, saved, NOW, "altered after it was made"),
                 (extended, saved, NOW, "altered after it was made"),
                 (saved, changed, NOW, "plan changed since it was made (answer)"),
                 (saved, saved, NOW + datetime.timedelta(days=8), "expired"),
                 ({"schema": "x"}, saved, NOW, "not a doku.deployment-plan/1"),
                 ({"schema": plan.SCHEMA}, saved, NOW, "incomplete")]
        for old, new, when, words in cases:
            with self.subTest(words=words), self.assertRaises(Refused) as caught:
                plan.verify(old, new, now=when)
            self.assertIn(words, str(caught.exception))

    def test_text_names_every_item_and_no_secret(self):
        document = checked()
        text_ = rendered(document)
        made = plan.build(document, text_, b"#!/bin/sh\n", SETTINGS, NOW)
        report = plan.text(document, made, SETTINGS, SETTINGS["deployment_profiles"]["single-ext4"])
        for heading in ("Intended physical machine", "Confirmed hardware identity", "Hardware discrepancies",
                        "Target installation disks", "Disks explicitly excluded", "Existing storage signatures",
                        "Intended network assignments", "Intended hostname", "Intended operating system",
                        "Installation profile", "Credentials prepared in Phase", "NetBox resources created or modified",
                        "Expected changes", "Known limitations", "Required operator actions"):
            self.assertIn(f"\n{heading}", report)
        self.assertIn(made["digest"], report)
        self.assertNotIn(PASSWORD, report)
        self.assertNotIn(tomllib.loads(text_)["global"]["root-password-hashed"], report)
        self.assertIn("approved for destruction", report)
        self.assertIn("no cluster join", report)
        blob = FIXTURE["ssh_public_keys"][0].split()[1]
        fingerprint = base64.b64encode(hashlib.sha256(base64.b64decode(blob)).digest()).decode().rstrip("=")
        self.assertIn(f"    ssh-ed25519 SHA256:{fingerprint} controller (synthetic)", report)
        self.assertIn("never checks the system serial or UUID", report)


class FakeEngine:
    """docker run …: reads the script, writes the ISO and what inspect-iso would print (a heading, then the TOML)."""
    def __init__(self, alter=None, fail=False, inspect=True, heading="Answer file embedded in the ISO:\n"):
        self.alter, self.fail, self.inspect, self.heading, self.calls, self.envs = alter, fail, inspect, heading, [], []
        self.boxes, self.staged = [], []

    def __call__(self, argv, env=None, **kwargs):
        self.calls.append(argv)
        self.envs.append(env)
        volumes = [argv[i + 1].split(":") for i, a in enumerate(argv) if a == "-v"]
        mounts = {v[1]: v[0] for v in volumes}
        read_only = {v[1] for v in volumes if v[2:] == ["ro"]}
        work = Path(mounts["/work"])
        self.boxes.append((work, sorted(p.name for p in work.iterdir())))
        script = argv[-1]
        output = re.search(r"--output /work/(\S+)", script).group(1)
        inspected = re.search(r"--show-sensitive > /work/(\S+)", script).group(1)
        # prepare-iso 9.2.14 stages a copy of the input ISO in --tmp, by default the input ISO's own directory
        # (proxmox-auto-install-assistant/src/main.rs): a read-only one fails as on a real host (#1107).
        source = re.search(r"prepare-iso (\S+)", script).group(1)
        staging = re.search(r"--tmp (\S+)", script)
        staging = staging.group(1) if staging else posixpath.dirname(source)
        self.staged.append(staging)
        if staging in read_only:
            return subprocess.CompletedProcess(argv, 1, "", "Error: Read-only file system (os error 30)")
        staged = Path(mounts[staging]) / f"{output}.tmp"
        staged.write_bytes(b"staged copy")
        staged.unlink()
        (work / output).write_bytes(b"synthetic iso")  # prepare-iso succeeded …
        if self.fail:
            return subprocess.CompletedProcess(argv, 1)  # … then a later step failed
        if not self.inspect:
            return subprocess.CompletedProcess(argv, 0)
        embedded = (work / "answer.toml").read_text()
        (work / inspected).write_text(self.heading + (self.alter(embedded) if self.alter else embedded))
        return subprocess.CompletedProcess(argv, 0)


class Iso(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="doku-proxmox-bootstrap-test-"))
        self.addCleanup(shutil.rmtree, self.dir)
        self.cache = self.dir / "cache"
        self.cache.mkdir()
        self.source = self.cache / "proxmox-ve_9.3-1.iso"
        self.source.write_bytes(b"synthetic official iso")
        self.settings = copy.deepcopy(SETTINGS)
        self.settings["iso"]["sha256"] = hashlib.sha256(b"synthetic official iso").hexdigest()
        self.settings_path = self.dir / "settings.yaml"
        self.settings_path.write_text(yaml.safe_dump(self.settings))
        self.input_path = self.dir / "input.json"
        self.input_path.write_text(json.dumps(FIXTURE))
        self.work = self.dir / "work"
        self.now = NOW
        self.authorized = None

    def cli(self, *args, run=None, env=True):
        out, err = io.StringIO(), io.StringIO()
        environment = {FIXTURE["secrets"]["root_password"]["key"]: PASSWORD} if env else {}
        with unittest.mock.patch.dict(os.environ, environment, clear=False), \
                unittest.mock.patch.object(plan, "utcnow", lambda: self.now), \
                unittest.mock.patch.object(answer.subprocess, "run", FakeRun()), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main([args[0], "--settings", str(self.settings_path), "--input", str(self.input_path), *args[1:]],
                            run=run or FakeEngine())
        return code, out.getvalue(), err.getvalue()

    def plan(self):
        code, out, err = self.cli("plan", "--workdir", str(self.work))
        self.assertEqual(code, 0, err)
        saved = json.loads((self.work / "plan.json").read_text())
        self.authorized = saved["digest"]
        return saved

    def iso(self, engine=None, digest=None, engine_name="docker"):
        digest = digest if digest is not None else (self.authorized or "0" * 64)
        return self.cli("iso", "--workdir", str(self.work), "--source-iso", str(self.source),
                        *(["--engine", engine_name] if engine_name else []), "--authorized-digest", digest, run=engine)

    def test_check_input(self):
        code, out, _ = self.cli("check-input", env=False)
        self.assertEqual(code, 0)
        self.assertIn("a valid doku.deployment-input/1 for syn-pve-01", out)

    def test_plan_then_iso(self):
        saved = self.plan()
        self.assertEqual(oct(self.work.stat().st_mode & 0o777), "0o700")
        engine = FakeEngine()
        code, out, err = self.iso(engine)
        self.assertEqual(code, 0, err)
        iso_path = self.work / "syn-pve-01-installer.iso"
        manifest = json.loads((self.work / "manifest.json").read_text())
        self.assertEqual(manifest["plan_digest"], saved["digest"])
        self.assertEqual(manifest["artifact"]["sha256"], hashlib.sha256(b"synthetic iso").hexdigest())
        for path in (iso_path, self.work / "answer.toml", self.work / "manifest.json"):
            self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600", path)
        self.assertFalse((self.work / "embedded-answer.txt").exists(), "the read-back answer is not kept")
        text = (self.work / "manifest.json").read_text()
        self.assertNotIn("identities", text, "no hashed identity: a hashed MAC or short serial is reversible")
        self.assertFalse((self.work / "partial-syn-pve-01-installer.iso").exists())
        self.assertNotIn(FIXTURE["secrets"]["root_password"]["key"], engine.envs[0], "the engine never holds the password")
        self.assertIn("PATH", engine.envs[0])
        for secret in (PASSWORD, "SYN-SYS-0001", "SYN_NVMe_512_SYN-DISK-0001", "02:00:00:00:00:01",
                       tomllib.loads((self.work / "answer.toml").read_text())["global"]["root-password-hashed"]):
            self.assertNotIn(secret, text, "the manifest is sanitized")
        (argv,) = engine.calls
        self.assertIn(f"{self.cache.resolve()}:/source:ro", argv)
        # Named for its run's directory, so that an interrupted build's container can be found and removed.
        name = argv[argv.index("--name") + 1]
        box = next(a.split(":")[0] for a in argv if a.endswith(":/work"))
        self.assertEqual(name, iso.container_name(box))
        self.assertRegex(name, r"^doku-proxmox-iso-run-[A-Za-z0-9_]+$")
        self.assertIn(self.settings["assistant"]["image"], argv)
        script = argv[-1]
        self.assertIn("prepare-iso /source/proxmox-ve_9.3-1.iso --fetch-from iso --answer-file /work/answer.toml", script)
        # The source stays read-only; the assistant stages its copy in the run's own directory (#1107).
        self.assertEqual(engine.staged, ["/work"])
        self.assertLess(script.index("sha256sum -c"), script.index("proxmox-auto-install-assistant="))
        self.assertLess(script.index("validate-answer"), script.index("prepare-iso"))
        self.assertLess(script.index("prepare-iso"), script.index("inspect-iso"))
        self.assertNotIn(PASSWORD, " ".join(argv))

    def test_iso_refusals(self):
        code, _, err = self.iso()
        self.assertEqual(code, 1)
        self.assertIn("no plan", err)
        self.plan()
        # The input changed after the plan: refused before the engine runs.
        changed = copy.deepcopy(FIXTURE)
        changed["network"]["address"] = "192.0.2.11/24"
        self.input_path.write_text(json.dumps(changed))
        engine = FakeEngine()
        code, _, err = self.iso(engine)
        self.assertEqual((code, engine.calls), (1, []))
        self.assertIn("the plan changed since it was made (answer, input)", err)
        self.input_path.write_text(json.dumps(FIXTURE))
        # The source ISO is not the pinned one.
        self.source.write_bytes(b"other bytes")
        code, _, err = self.iso(engine)
        self.assertEqual((code, engine.calls), (1, []))
        self.assertIn("differs from the pinned one", err)
        self.source.write_bytes(b"synthetic official iso")
        # The assistant fails after writing the ISO, inspect-iso writes nothing, or another answer is embedded: no ISO
        # is left under any name, nor the manifest of the earlier, good build.
        self.assertEqual(self.iso()[0], 0)
        self.assertTrue((self.work / "manifest.json").exists())
        for engine, words in ((FakeEngine(fail=True), "the assistant failed"),
                              (FakeEngine(inspect=False), "inspect-iso wrote nothing"),
                              (FakeEngine(alter=lambda t: t.replace("power-off", "reboot")), "not the planned one"),
                              (FakeEngine(alter=lambda t: "garbage"), "printed no answer file"),
                              (FakeEngine(alter=lambda t: t + "\nextra = 1\n"), "not the planned one")):
            with self.subTest(words=words):
                code, _, err = self.iso(engine)
                self.assertEqual(code, 1)
                self.assertIn(words, err)
                left = sorted(p.name for p in self.work.iterdir())
                self.assertEqual(left, ["answer.toml", "first-boot.sh", "plan.json", "plan.txt"], left)
        # No container engine.
        with unittest.mock.patch.object(cli.shutil, "which", lambda name: None):
            code, _, err = self.iso(engine_name=None)
        self.assertEqual(code, 1)
        self.assertIn("docker or podman is needed", err)
        # Without the password, refused, and the message names the reference, not a value.
        code, _, err = self.cli("plan", "--workdir", str(self.work), env=False)
        self.assertEqual(code, 1)
        self.assertIn("SYN_ROOT_PASSWORD is not in the environment", err)

    def test_each_run_has_its_own_directory(self):
        """The container's /work is a fresh directory per run, holding only the answer and the first-boot script, and
        gone once the run ends: a container left running by an interrupted build writes nowhere that matters."""
        self.plan()
        engine = FakeEngine()
        self.assertEqual(self.iso(engine)[0], 0)
        self.assertEqual(self.iso(engine)[0], 0)
        (first, seen), (second, _) = engine.boxes
        self.assertNotEqual(first, second)
        self.assertEqual((first.parent, first.name[:4]), (self.work.resolve(), "run-"))
        self.assertEqual(seen, ["answer.toml", "first-boot.sh"], "no plan, input or earlier artifact inside")
        self.assertFalse(first.exists() or second.exists())
        self.assertEqual(oct(self.work.stat().st_mode & 0o777), "0o700")
        # Interrupted while the engine runs: the run's directory goes, nothing under the ISO's name.
        def interrupted(argv, **kwargs):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.iso(interrupted)
        self.assertEqual(sorted(p.name for p in self.work.iterdir()), ["answer.toml", "first-boot.sh", "plan.json", "plan.txt"])

    def test_no_iso_without_its_manifest(self):
        self.plan()
        real = iso.write_private
        def full_disk(path, data, mode=0o600):
            if Path(path).name == "manifest.json":
                raise OSError(28, "No space left on device")
            return real(path, data, mode)
        with unittest.mock.patch.object(iso, "write_private", full_disk), self.assertRaises(OSError):
            self.iso()
        self.assertFalse((self.work / "syn-pve-01-installer.iso").exists())
        self.assertFalse((self.work / "manifest.json").exists())

    def test_a_new_plan_clears_the_artifacts_of_the_old_one(self):
        self.plan()
        self.assertEqual(self.iso()[0], 0)
        built = [self.work / "syn-pve-01-installer.iso", self.work / "manifest.json"]
        self.plan()  # the same digest: the ISO still belongs to it
        self.assertTrue(all(p.exists() for p in built))
        changed = copy.deepcopy(FIXTURE)
        changed["network"]["address"] = "192.0.2.11/24"
        self.input_path.write_text(json.dumps(changed))
        self.plan()  # another digest: the old ISO and manifest go
        self.assertFalse([p for p in built if p.exists()])

    def test_authorization_through_the_command(self):
        """iso needs the authorized digest, which must be this plan's; an altered or expired plan.json is refused."""
        saved = self.plan()
        for digest, words in (("", "--authorized-digest"), ("x" * 64, "--authorized-digest"),
                              ("a" * 64, "is not this plan's")):
            engine = FakeEngine()
            with self.subTest(digest=digest):
                code, _, err = self.iso(engine, digest=digest)
                self.assertEqual((code, engine.calls), (1, []))
                self.assertIn(words, err)
        # Authorized A; the input then names another disk and the plan is made again (digest B): A builds nothing.
        changed = copy.deepcopy(FIXTURE)
        changed["disks"][0]["udev"]["ID_SERIAL"] = "SYN_NVMe_512_SYN-DISK-0009"
        self.input_path.write_text(json.dumps(changed))
        self.plan()
        engine = FakeEngine()
        code, _, err = self.iso(engine, digest=saved["digest"])
        self.assertEqual((code, engine.calls), (1, []))
        self.assertIn("is not this plan's", err)
        self.input_path.write_text(json.dumps(FIXTURE))
        self.plan()
        # plan.json edited to last longer: altered.
        extended = json.loads((self.work / "plan.json").read_text())
        extended["valid_until"] = "2099-01-01T00:00:00Z"
        (self.work / "plan.json").write_text(json.dumps(extended))
        code, _, err = self.iso()
        self.assertEqual(code, 1)
        self.assertIn("altered after it was made", err)
        # Past the observation's time plus the validity: expired, and planning again does not help.
        self.plan()
        self.now = NOW + datetime.timedelta(days=8)
        code, _, err = self.iso()
        self.assertEqual(code, 1)
        self.assertIn("expired", err)
        code, _, err = self.cli("plan", "--workdir", str(self.work))
        self.assertEqual(code, 1)
        self.assertIn("observe the machine again", err)

    def test_settings_refusals(self):
        good = copy.deepcopy(self.settings)
        cases = [("iso", "url", "http://iso.example.test/proxmox-ve_9.3-1.iso"),
                 ("iso", "url", "https://iso.example.test/proxmox-ve_9.2-1.iso"),
                 ("iso", "sha256", "abc"),
                 ("assistant", "image", "debian:13-slim"),
                 ("assistant", "package_version", "9.2"),
                 ("assistant", "repository", "http://x/ y")]
        for section, key, value in cases:
            broken = copy.deepcopy(good)
            broken[section][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(Refused):
                cli.check_settings(broken)
        broken = copy.deepcopy(good)
        del broken["plan_validity_days"]
        with self.assertRaises(Refused):
            cli.check_settings(broken)


class FirstBoot(unittest.TestCase):
    def test_script(self):
        text = cli.FIRST_BOOT.read_text()
        self.assertTrue(text.startswith("#!/bin/sh\n"))
        commands = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        first = lambda word: next(i for i, c in enumerate(commands) if word in c)  # noqa: E731
        self.assertLess(first("ssh-host-keys.issue"), first("doku-install-report"), "fingerprints first")
        self.assertNotIn("set -e", text, "a failing fact never stops the script")
        for forbidden in ("pvecm", "curl", "wget", "mkfs", "wipefs"):
            self.assertFalse([c for c in commands if forbidden in c], forbidden)
        # The one setting it makes (review 2, decision 3): its only service command reloads ssh, after `sshd -t`.
        self.assertEqual([c.strip() for c in commands if "systemctl" in c], ["systemctl reload ssh"])
        self.assertLess(first("sshd -t"), first("systemctl reload ssh"))
        self.assertIn("fact root-login root_key_only /etc/ssh/sshd_config.d", commands)
        subprocess.run(["sh", "-n", str(cli.FIRST_BOOT)], check=True)

    def root_key_only(self, sshd_ok):
        """The script's root_key_only function, run alone in sh against a scratch directory and stand-ins for sshd
        and systemctl that log their arguments."""
        text = cli.FIRST_BOOT.read_text()
        function = text[text.index("root_key_only() {"):]
        function = function[:function.index("\n}\n") + 3]
        with tempfile.TemporaryDirectory() as base:
            base = Path(base)
            (base / "bin").mkdir()
            (base / "bin/sshd").write_text(f'#!/bin/sh\necho "sshd $*" >> "{base}/log"\nexit {0 if sshd_ok else 255}\n')
            (base / "bin/systemctl").write_text(f'#!/bin/sh\necho "systemctl $*" >> "{base}/log"\n')
            for name in ("sshd", "systemctl"):
                (base / "bin" / name).chmod(0o755)
            done = subprocess.run(["sh", "-c", function + f'root_key_only "{base}/sshd_config.d"'], capture_output=True,
                                  text=True, env={"PATH": f"{base}/bin:/usr/bin:/bin"})
            log = (base / "log").read_text().splitlines()
            files = {p.name: p.read_text() for p in (base / "sshd_config.d").iterdir()}
        return done.returncode, done.stdout, log, files

    def test_root_key_only(self):
        code, _, log, files = self.root_key_only(sshd_ok=True)
        self.assertEqual((code, log), (0, ["sshd -t", "systemctl reload ssh"]))
        self.assertEqual(list(files), ["10-doku-root-key-only.conf"])
        self.assertIn("\nPermitRootLogin prohibit-password\n", files["10-doku-root-key-only.conf"])
        code, out, log, files = self.root_key_only(sshd_ok=False)
        self.assertEqual((code, log, files), (1, ["sshd -t"], {}), "a refused configuration: removed, nothing reloaded")
        self.assertIn("refused", out)


if __name__ == "__main__":
    unittest.main()
