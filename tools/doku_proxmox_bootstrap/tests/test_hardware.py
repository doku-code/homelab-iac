"""Hardware profiles apart from deployment profiles (#1189): their validation, in the site's settings check."""
import copy
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))

import yaml  # noqa: E402

from doku_proxmox_bootstrap import Refused, cli, hardware  # noqa: E402

SETTINGS = yaml.safe_load((HERE / "fixtures/settings.yaml").read_text())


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


if __name__ == "__main__":
    unittest.main()
