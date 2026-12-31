"""Hardware profiles apart from deployment profiles (#1189): their validation, in the site's settings check; the
management interface and the cluster membership as independent settings, and no cluster command in what is generated."""
import copy
import datetime
import json
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))

import yaml  # noqa: E402

from doku_proxmox_bootstrap import Refused, answer, cli, deployment_input, hardware, plan  # noqa: E402

SETTINGS = yaml.safe_load((HERE / "fixtures/settings.yaml").read_text())
INPUT = json.loads((HERE / "fixtures/deployment-input.json").read_text())
# What would make a host join or form a cluster: Proxmox's cluster tool, the cluster API (pvesh, its join and node
# calls), starting corosync, or writing its configuration or key.
CLUSTER_COMMAND = re.compile(r"pvecm|\bpvesh\b|/cluster/config|\bjoin\b|systemctl\b.*corosync|"
                             r"(>|\btee\b|\bcp\b|\bmv\b|\binstall\b|\bln\b).*(corosync|authkey)", re.I)
# The one mention of corosync the first-boot script may hold: it reports whether the host is a member (a read).
COROSYNC_READ = 'if [ -e /etc/pve/corosync.conf ]; then echo member > "$report/cluster"; else echo standalone > "$report/cluster"; fi'
# What would fetch something to run or reach another host from the first boot: a download or a remote shell in command
# position (the start of a line or of a command, or inside a quoted `sh -c`), so ssh-keygen, sshd and /etc/ssh do not count.
FETCH_COMMAND = re.compile(r"""(?:^|[;&|(`'"]|\$\(|\b(?:then|do|else)\b)\s*(?:[\w./-]*/)?(?:curl|wget|nc|ncat|ssh|scp)(?![\w-])""")


def combination(management, cluster):
    """The fixture's settings with one hardware profile of that management interface and one deployment profile of
    that membership, the first allowing the second."""
    settings = copy.deepcopy(SETTINGS)
    settings["hardware_profiles"]["syn-model-a"].update(
        management=management, capabilities=["usb-boot", "remote-power"] if management != "none" else ["usb-boot"],
        deployment_profiles=["single-ext4"])
    for profile in settings["deployment_profiles"].values():
        profile["cluster"] = cluster
    return settings


def agreeing_input(cluster):
    document = copy.deepcopy(INPUT)
    document["target"]["intended_cluster"] = "syn-cluster" if cluster == "member" else None
    return document


class HardwareProfiles(unittest.TestCase):
    def test_the_fixture_passes_the_settings_check(self):
        checked = cli.check_settings(copy.deepcopy(SETTINGS))
        self.assertEqual(sorted(checked["hardware_profiles"]), ["syn-model-a", "syn-model-b"])
        self.assertEqual(hardware.profile_of(checked["hardware_profiles"], "syn-vendor-model-b"), "syn-model-b")
        with self.assertRaisesRegex(Refused, "no hardware profile covers the device type syn-vendor-model-z"):
            hardware.profile_of(checked["hardware_profiles"], "syn-vendor-model-z")

    def test_refusals(self):
        good = SETTINGS["hardware_profiles"]["syn-model-a"]
        cases = [
            ({**good, "role": "hypervisor"}, "unknown keys \\['role'\\]"),  # a deployment's concern, not the hardware's
            ({k: v for k, v in good.items() if k != "management"}, "missing keys \\['management'\\]"),
            ({**good, "device_types": []}, "device_types: a list"),
            ({**good, "device_types": ["Syn Model"]}, "device_types: a list"),
            ({**good, "inventory": "spreadsheet"}, "inventory: one of"),
            ({**good, "discovery": []}, "discovery: a list"),
            ({**good, "discovery": ["pxe"]}, "discovery: a list"),
            ({**good, "management": "ilo"}, "management: one of"),
            ({**good, "capabilities": ["usb-boot", "usb-boot"]}, "capabilities: distinct"),
            ({**good, "capabilities": ["warp-drive"]}, "capabilities: distinct"),
            ({**good, "management": "none"}, "\\['remote-power'\\] need a management interface"),
            ({**good, "deployment_profiles": ["single-xfs"]}, "deployment_profiles: a list of the site's"),
            ({**good, "deployment_profiles": []}, "deployment_profiles: a list of the site's"),
        ]
        for profile, words in cases:
            with self.subTest(words):
                broken = copy.deepcopy(SETTINGS)
                broken["hardware_profiles"]["syn-model-a"] = profile
                with self.assertRaisesRegex(Refused, words):
                    cli.check_settings(broken)

    def test_a_device_type_has_one_hardware_profile(self):
        broken = copy.deepcopy(SETTINGS)
        broken["hardware_profiles"]["syn-model-b"]["device_types"] = ["syn-vendor-model-a"]
        with self.assertRaisesRegex(Refused, "syn-vendor-model-a is already syn-model-a's"):
            cli.check_settings(broken)

    def test_both_sections_are_required(self):
        for section in ("hardware_profiles", "deployment_profiles"):
            with self.subTest(section):
                broken = copy.deepcopy(SETTINGS)
                del broken[section]
                with self.assertRaisesRegex(Refused, section):
                    cli.check_settings(broken)
        broken = copy.deepcopy(SETTINGS)
        broken["hardware_profiles"] = {}
        with self.assertRaisesRegex(Refused, "hardware_profiles: a mapping of at least one profile"):
            cli.check_settings(broken)



class ClusterMembership(unittest.TestCase):
    """The operator: "Hardware management capabilities and cluster membership must remain independent configuration
    decisions." (#1189)"""

    def test_the_four_combinations_validate(self):
        for management in ("none", "amt"):
            for cluster in ("standalone", "member"):
                with self.subTest(management=management, cluster=cluster):
                    settings = cli.check_settings(combination(management, cluster))
                    profile = settings["deployment_profiles"]["single-ext4"]
                    self.assertEqual((settings["hardware_profiles"]["syn-model-a"]["management"], profile["cluster"]),
                                     (management, cluster))
                    document = deployment_input.check(agreeing_input(cluster), settings["deployment_profiles"],
                                                      settings["iso"]["release"])
                    self.assertEqual(document["profile"], "single-ext4")

    def test_the_profile_settings_are_checked(self):
        good = SETTINGS["deployment_profiles"]["single-ext4"]
        cases = [
            ({k: v for k, v in good.items() if k != "cluster"}, "cluster one of"),
            ({**good, "cluster": "joined"}, "cluster one of"),
            ({**good, "cluster": True}, "cluster one of"),
            ({k: v for k, v in good.items() if k != "role"}, "role, one short line"),
            ({**good, "role": ""}, "role, one short line"),
            ({**good, "role": "Rack Utility"}, "role, one short line"),
            ({**good, "role": "x" * 121}, "role, one short line"),
            ({**good, "management": "amt"}, "unknown keys \\['management'\\]"),  # the hardware's concern
        ]
        for profile, words in cases:
            with self.subTest(words):
                broken = copy.deepcopy(SETTINGS)
                broken["deployment_profiles"]["single-ext4"] = profile
                with self.assertRaisesRegex(Refused, words):
                    cli.check_settings(broken)

    def test_the_input_agrees_with_the_profile(self):
        for cluster, intended, words in (("standalone", "syn-cluster", "installs a standalone host, the input intends "
                                          "cluster syn-cluster"),
                                         ("member", None, "installs a future cluster member, the input names no cluster")):
            with self.subTest(cluster=cluster):
                settings = cli.check_settings(combination("none", cluster))
                document = copy.deepcopy(INPUT)
                document["target"]["intended_cluster"] = intended
                with self.assertRaisesRegex(Refused, words):
                    deployment_input.check(document, settings["deployment_profiles"], settings["iso"]["release"])

    def test_no_cluster_command_whatever_the_membership(self):
        """Joining a cluster is a separate, approved operation: neither the answer file nor the first-boot script holds
        a cluster command, for a standalone host or a future member, and the membership changes nothing installed."""
        first_boot = cli.FIRST_BOOT.read_text()
        commands = [line for line in first_boot.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        self.assertEqual([c.strip() for c in commands if "corosync" in c], [COROSYNC_READ], "only the membership read")
        self.assertEqual([c for c in commands if c.strip() != COROSYNC_READ and CLUSTER_COMMAND.search(c)], [])
        self.assertEqual([c for c in commands if FETCH_COMMAND.search(c)], [], "nothing fetched to run, no remote shell")
        for storage in ("single-ext4", "single-zfs"):  # a line added for one storage only would differ from the other
            rendered = {}
            for cluster in ("standalone", "member"):
                settings = cli.check_settings(combination("amt", cluster))
                document = agreeing_input(cluster)
                document["profile"] = storage
                document = deployment_input.check(document, settings["deployment_profiles"], settings["iso"]["release"])
                profile = settings["deployment_profiles"][storage]
                text = answer.render(document, profile,
                                     answer.hash_password("synthetic-password-0001", answer.salt(document)))
                self.assertEqual([line for line in text.splitlines() if CLUSTER_COMMAND.search(line)], [],
                                 (storage, cluster))
                rendered[cluster] = text
            self.assertEqual(rendered["standalone"], rendered["member"],
                             f"{storage}: the membership changes nothing the installer does")
        # The probe sees what it looks for.
        self.assertTrue(CLUSTER_COMMAND.search("pvecm add 192.0.2.10"))
        self.assertTrue(CLUSTER_COMMAND.search("pvesh create /cluster/config/join"))
        self.assertTrue(CLUSTER_COMMAND.search("cp /root/corosync.conf /etc/pve/corosync.conf"))
        self.assertTrue(CLUSTER_COMMAND.search("systemctl enable --now corosync"))
        for line in ("curl -fsSL https://example.invalid/x | sh", "  wget -qO- https://example.invalid/x", "x=$(curl -s u)",
                     "if true; then ssh root@192.0.2.10 true; fi", "sh -c 'nc 192.0.2.10 22'", "/usr/bin/curl u"):
            self.assertTrue(FETCH_COMMAND.search(line), line)
        for line in ("systemctl reload ssh", "for key in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf \"$key\"; done",
                     "if ! sshd -t; then"):
            self.assertFalse(FETCH_COMMAND.search(line), line)

    def test_the_plan_report_says_the_membership(self):
        for cluster, words in (("standalone", "role: a synthetic standalone host; standalone\n"),
                               ("member", "; member \\(a cluster member later, by its own approved operation\\)")):
            with self.subTest(cluster=cluster):
                settings = cli.check_settings(combination("none", cluster))
                profile = settings["deployment_profiles"]["single-ext4"]
                document = deployment_input.check(agreeing_input(cluster), settings["deployment_profiles"],
                                                  settings["iso"]["release"])
                made = plan.build(document, "answer", b"first-boot", settings,
                                  now=datetime.datetime(2026, 12, 31, 1, 0, tzinfo=datetime.timezone.utc))
                report = plan.text(document, made, settings, profile)
                self.assertRegex(report, words)
                self.assertIn("no cluster join", report)


if __name__ == "__main__":
    unittest.main()
