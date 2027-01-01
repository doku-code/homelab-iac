"""The two-disk ZFS mirror (#1236 increment 2, the lead's decisions in comment 5322): the one multi-disk profile, its two
filters (two different udev keys, filter-match any) and the refusals that keep each filter to exactly one disk.

That the installer then takes exactly these two disks is an assumption until the validation run shows it; these tests
show what the generator writes and refuses. Synthetic fixtures only.
"""
import copy
import datetime
import sys
import tomllib
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

from doku_proxmox_bootstrap import Refused, answer, cli, deployment_input, plan, validation  # noqa: E402
from test_generator import FIXTURE, NOW, SETTINGS, hashed  # noqa: E402

NVME, SATA = "SYN_NVMe_512_SYN-DISK-0001", "SYN_SATA_1000_SYN-DISK-0002"
MIRROR = {"role": "a synthetic standalone host on a zfs mirror", "cluster": "standalone", "disks": 2, "filesystem": "zfs",
          "min_size_bytes": 64000000000, "zfs": {"raid": "raid1", "ashift": 12, "compress": "lz4"},
          "reboot_mode": "power-off", "first_boot_ordering": "fully-up"}
PROFILES = {**SETTINGS["deployment_profiles"], "mirror-zfs": MIRROR}
SITE = {**SETTINGS, "deployment_profiles": PROFILES}


def mirror_input(change=None):
    """The input fixture as a mirror: the NVMe and the SATA disk the targets, every signature on them approved."""
    document = copy.deepcopy(FIXTURE)
    document["profile"] = "mirror-zfs"
    for disk in document["disks"]:
        disk["role"] = "target"
        disk["approved_for_destruction"] = [s["fingerprint"] for s in disk["signatures"]]
    if change:
        change(document)
    return document


def extra_disk(udev, signatures=()):
    """An excluded disk of the input, with the given identity."""
    return {"role": "excluded", "kind": "sata", "model": "SYN Extra", "size_bytes": 4000000000, "removable": False,
            "udev": udev, "signatures": list(signatures), "approved_for_destruction": []}


def check(document):
    return deployment_input.check(document, PROFILES, SETTINGS["iso"]["release"])


def refusal(document):
    with unittest.TestCase().assertRaises(Refused) as caught:
        check(document)
    return str(caught.exception)


class Profile(unittest.TestCase):
    def test_the_one_multi_disk_shape(self):
        profiles = {"mirror-zfs": MIRROR}
        self.assertIs(answer.check_profiles(profiles), profiles)
        bad = {"ext4 on two disks": {**MIRROR, "filesystem": "ext4", "zfs": {}, "lvm": {"swapsize": 4}},
               "xfs on two disks": {**MIRROR, "filesystem": "xfs", "zfs": {}},
               "raid0 on two disks": {**MIRROR, "zfs": {"raid": "raid0"}},
               "raid1 on one disk": {**MIRROR, "disks": 1},
               "three disks": {**MIRROR, "disks": 3, "zfs": {"raid": "raidz1"}},
               "a boolean": {**MIRROR, "disks": True},
               "no raid named": {**MIRROR, "zfs": {"ashift": 12}}}
        for name, profile in bad.items():
            with self.subTest(name), self.assertRaises(Refused):
                answer.check_profiles({"p": profile})
        answer.check_profiles(SETTINGS["deployment_profiles"])  # the one-disk profiles as before


class ValidationProfile(unittest.TestCase):
    def test_the_mirror_is_the_validation_runs_only(self):
        """The lead's decision 1 (comment 5322): the run's settings, never the site's deployment profiles."""
        settings = {**SETTINGS, "deployment_profiles": {**SETTINGS["deployment_profiles"],
                                                        "validation": SETTINGS["deployment_profiles"]["single-ext4"]}}
        profiles = validation.validation_profiles(settings)
        mirror = profiles[validation.MIRROR_PROFILE]
        self.assertEqual((mirror["disks"], mirror["filesystem"], mirror["zfs"]), (2, "zfs", {"raid": "raid1"}))
        self.assertEqual(mirror["cluster"], "standalone")
        self.assertNotIn(validation.MIRROR_PROFILE, settings["deployment_profiles"], "the settings are not changed")
        nvme = profiles[validation.NVME_PROFILE]
        self.assertEqual((nvme["disks"], nvme["filesystem"], nvme["min_size_bytes"]), (1, "ext4", validation.NVME_MIN_BYTES))
        self.assertNotIn(validation.NVME_PROFILE, settings["deployment_profiles"], "the settings are not changed")
        with self.assertRaises(Refused):
            validation.validation_profiles({**settings, "deployment_profiles": profiles})


    def test_the_stages_take_two_disks_as_the_validation_mirror_only(self):
        """Review of comment 5378, finding 7: whatever settings file a stage is given, a profile on two disks is the
        validation mirror, made from `validation` and unchanged; so is the NVMe cases' profile."""
        site = copy.deepcopy(SETTINGS)
        site["deployment_profiles"]["validation"] = copy.deepcopy(SETTINGS["deployment_profiles"]["single-ext4"])
        made = validation.protection_settings(site)
        cli.check_settings(copy.deepcopy(made))  # the run's own settings file
        mirror = made["deployment_profiles"][validation.MIRROR_PROFILE]
        nvme = made["deployment_profiles"][validation.NVME_PROFILE]
        for name, profile, words in (
                ("site-mirror", mirror, "two disks only as the validation run's mirror"),
                (validation.MIRROR_PROFILE, {**mirror, "cluster": "member"}, "never changed"),
                (validation.MIRROR_PROFILE, {**mirror, "role": "proxmox cluster node"}, "never changed"),
                (validation.NVME_PROFILE, {**nvme, "min_size_bytes": 1000}, "never changed")):
            altered = copy.deepcopy(made)
            altered["deployment_profiles"][name] = profile
            with self.assertRaises(Refused) as caught:
                cli.check_settings(altered)
            self.assertIn(words, str(caught.exception), name)
        without = copy.deepcopy(made)
        del without["deployment_profiles"]["validation"]
        with self.assertRaises(Refused) as caught:
            cli.check_settings(without)
        self.assertIn("made from the profile `validation`", str(caught.exception))


    def test_the_validation_profiles_are_for_the_validation_domain_only(self):
        """Round 2 of the review, finding 5: an input naming a validation-only profile is refused unless its domain is
        the validation runs' reserved one."""
        self.assertEqual((validation.MIRROR_PROFILE, validation.NVME_PROFILE), deployment_input.VALIDATION_ONLY_PROFILES)
        profiles = {**PROFILES, validation.MIRROR_PROFILE: MIRROR}
        for domain, refused in (("example.test", True), ("validation.invalid.example", True), ("invalid", True),
                                (deployment_input.VALIDATION_DOMAIN, False)):
            document = mirror_input()
            document["profile"], document["host"]["domain"] = validation.MIRROR_PROFILE, domain
            document["host"]["mailto"] = f"root@{domain}"
            if refused:
                with self.assertRaises(Refused) as caught:
                    deployment_input.check(document, profiles, SETTINGS["iso"]["release"])
                self.assertIn(f"{validation.MIRROR_PROFILE} is a validation profile", str(caught.exception))
            else:
                deployment_input.check(document, profiles, SETTINGS["iso"]["release"])
        document = mirror_input()  # a site profile of another name: no domain asked
        self.assertNotEqual(document["host"]["domain"], deployment_input.VALIDATION_DOMAIN)
        check(document)


class Filters(unittest.TestCase):
    def test_two_keys_and_filter_match_any(self):
        document = check(mirror_input())
        self.assertEqual([(name, value) for _, name, value in deployment_input.filters(document)],
                         [("ID_SERIAL", NVME), ("ID_SERIAL_SHORT", "SYN-DISK-0002")])
        parsed = tomllib.loads(answer.render(document, MIRROR, hashed(document)))
        self.assertEqual(parsed["disk-setup"], {"filesystem": "zfs", "filter-match": "any",
                                                "filter": {"ID_SERIAL": NVME, "ID_SERIAL_SHORT": "SYN-DISK-0002"},
                                                "zfs": {"raid": "raid1", "ashift": 12, "compress": "lz4"}})

    def test_one_disk_unchanged(self):
        document = deployment_input.check(copy.deepcopy(FIXTURE), PROFILES, SETTINGS["iso"]["release"])
        parsed = tomllib.loads(answer.render(document, PROFILES["single-ext4"], hashed(document)))
        self.assertEqual(parsed["disk-setup"]["filter"], {"ID_SERIAL": NVME})
        self.assertNotIn("filter-match", parsed["disk-setup"])

    def test_the_wwn_when_the_short_serial_is_taken(self):
        """The second target takes the first key the first target's filter does not use."""
        def swap(document):
            document["disks"].reverse()  # the SATA disk first: it keeps ID_SERIAL, the NVMe takes ID_SERIAL_SHORT
        document = check(mirror_input(swap))
        self.assertEqual([(name, value) for _, name, value in deployment_input.filters(document)],
                         [("ID_SERIAL", SATA), ("ID_SERIAL_SHORT", "SYN-DISK-0001")])

        def short_only_first(document):
            del document["disks"][0]["udev"]["ID_SERIAL"]  # NVMe by ID_SERIAL_SHORT, the SATA disk by ID_SERIAL
        document = check(mirror_input(short_only_first))
        self.assertEqual([name for _, name, _ in deployment_input.filters(document)], ["ID_SERIAL_SHORT", "ID_SERIAL"])


class Refusals(unittest.TestCase):
    """Each filter matches exactly one disk of the input; otherwise nothing is planned."""

    def test_a_third_disk_matching_a_filter(self):
        for udev in ({"ID_SERIAL": "SYN_Other", "ID_SERIAL_SHORT": "SYN-DISK-0002"},  # the second target's filter
                     {"ID_SERIAL": NVME}):  # the first target's
            with self.subTest(udev):
                message = refusal(mirror_input(lambda d: d["disks"].append(extra_disk(udev))))
                self.assertIn("the filter would match both", message)

    def test_a_filter_matching_the_other_target(self):
        def same_short(document):
            document["disks"][0]["udev"]["ID_SERIAL_SHORT"] = "SYN-DISK-0002"
        self.assertIn("the filter would match both", refusal(mirror_input(same_short)))

    def test_no_second_key(self):
        def serial_only(document):
            document["disks"][1]["udev"] = {"ID_SERIAL": SATA}
        self.assertIn("one answer file cannot name both disks", refusal(mirror_input(serial_only)))

    def test_a_glob_character(self):
        def glob(document):
            document["disks"][1]["udev"]["ID_SERIAL_SHORT"] = "SYN-DISK-000*"
        # The schema's identity pattern already leaves glob characters out; meaning() names them if it ever widens.
        self.assertRegex(refusal(mirror_input(glob)), r"ID_SERIAL_SHORT: 'SYN-DISK-000\*' does not match|glob character")

    def test_the_number_of_targets(self):
        def one(document):
            document["disks"][1].update(role="excluded", approved_for_destruction=[])
            document["disks"][1]["signatures"] = []
        self.assertIn("installs on 2 disk(s), the input selects 1", refusal(mirror_input(one)))

        def three(document):
            third = extra_disk({"ID_SERIAL": "SYN_Third", "ID_SERIAL_SHORT": "SYN-THIRD"})
            third["role"], third["size_bytes"] = "target", 128000000000
            document["disks"].append(third)
        self.assertIn("installs on 2 disk(s), the input selects 3", refusal(mirror_input(three)))
        with self.assertRaises(Refused):  # the renderer counts as well, for an input that skipped the check
            answer.render(mirror_input(one), MIRROR, hashed(mirror_input()))

    def test_foreign_metadata_beside_the_mirror(self):
        """A pool beside a zfs installation is refused (the installer would rename it); a volume group is not."""
        pool = extra_disk({"ID_SERIAL": "SYN_Foreign"}, [{"kind": "zfs_member", "fingerprint": "ef" * 16}])
        self.assertIn("zfs_member", refusal(mirror_input(lambda d: d["disks"].append(pool))))
        group = extra_disk({"ID_SERIAL": "SYN_Foreign"}, [{"kind": "lvm2_member", "fingerprint": "ef" * 16}])
        check(mirror_input(lambda d: d["disks"].append(group)))


class Plan(unittest.TestCase):
    def test_the_plan_binds_both_filters(self):
        document = check(mirror_input())
        text = answer.render(document, MIRROR, hashed(document))
        made = plan.build(document, text, b"#!/bin/sh\n", SITE, NOW)
        self.assertEqual(made["bound"]["target_disks"], [{"property": "ID_SERIAL", "value": NVME},
                                                         {"property": "ID_SERIAL_SHORT", "value": "SYN-DISK-0002"}])
        report = plan.text(document, made, SITE, MIRROR)
        self.assertIn("selected by ID_SERIAL_SHORT=SYN-DISK-0002", report)
        self.assertIn("the two target disks are repartitioned as one ZFS mirror", report)
        self.assertIn("that it takes exactly these two is assumed", report)
        self.assertIn("zfs raid1", report)
        plan.verify(made, plan.build(document, text, b"#!/bin/sh\n", SITE, NOW), NOW + datetime.timedelta(hours=1))
        swapped = check(mirror_input(lambda d: d["disks"].reverse()))
        other = plan.build(swapped, answer.render(swapped, MIRROR, hashed(swapped)), b"#!/bin/sh\n", SITE, NOW)
        self.assertNotEqual(other["digest"], made["digest"], "another filter, another plan")


if __name__ == "__main__":
    unittest.main()
