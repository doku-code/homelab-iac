"""The provisioning data contracts (#1152): each schema file, its fixture, its producer and its consumers.

Every fixture is synthetic and valid. The ones a producer makes are what that producer makes of the synthetic inputs,
byte for byte: regenerate them with DOKU_WRITE_CONTRACT_FIXTURES=1 after a change, and review the difference.
"""
import copy
import datetime
import ipaddress
import json
import os
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

from doku_proxmox_bootstrap import Refused, cli, contracts, deployment_input, installation_result, plan  # noqa: E402
from test_generator import NOW, SETTINGS, checked, rendered  # noqa: E402

FIXTURES = HERE / "fixtures"
WRITE_ENV = "DOKU_WRITE_CONTRACT_FIXTURES"
INSTALLED = json.loads((FIXTURES / "installed-system.json").read_text())
VERIFIED = NOW + datetime.timedelta(hours=1)
# One fixture per contract and major this package is authoritative for.
FIXTURE_OF = {
    "doku.hardware-observation/1": "hardware-observation.json",
    "doku.deployment-input/1": "deployment-input.json",
    "doku.deployment-plan/1": "deployment-plan.json",
    "doku.installation-result/1": "installation-result.json",
}
# Synthetic only: documentation and loopback addresses, locally administered MACs, reserved domain names.
SYNTHETIC_NETS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "127.0.0.0/8")]
RESERVED_DOMAINS = (".test", ".invalid", ".example")
# A check's name (installed.address, …) is not a host name.
CHECK_NAME = re.compile(r"(installed|install|negative|debian|target|answer|iso|excluded)\.[a-z0-9_.-]+")
HOST_NAME = re.compile(r"(?:https://)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}(/.*)?")


def strings(value):
    """Every string of a JSON document, keys included."""
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from strings(child)
    elif isinstance(value, str):
        yield from value.split()


def fixture_input():
    return checked(json.loads((FIXTURES / "deployment-input.json").read_text()))


def fixture_plan():
    """The plan the real generator makes of the input fixture (the package tests' openssl stand-in, a fixed time)."""
    document = fixture_input()
    return plan.build(document, rendered(document), cli.FIRST_BOOT.read_bytes(), SETTINGS, NOW)


def fixture_result(observed=None):
    """The installation result the real producer makes of the plan and the installed-system fixture."""
    document, observed = fixture_input(), observed or INSTALLED["observed"]
    checks = installation_result.verification(document, observed, INSTALLED["pinned_host_key"])
    return installation_result.build(fixture_plan(), document, installation_result.report_of(observed), checks,
                                     verified=VERIFIED)


def text(document):
    return json.dumps(document, indent=1, sort_keys=True) + "\n"


def object_nodes(node, path="$"):
    """(path, node) of every schema node that describes an object."""
    if isinstance(node, dict):
        kind = node.get("type")
        if kind == "object" or (isinstance(kind, list) and "object" in kind):
            yield path, node
        for key, child in node.items():
            yield from object_nodes(child, f"{path}.{key}")
    elif isinstance(node, list):
        for index, child in enumerate(node):
            yield from object_nodes(child, f"{path}[{index}]")


class Schemas(unittest.TestCase):
    def test_every_contract_has_one_closed_schema(self):
        """Named doku.<name>/<major>, the file's $id, title and schema constant agree; every object is closed (policy 2)."""
        self.assertEqual(sorted(p.name for p in contracts.SCHEMAS.glob("*.json")), sorted(contracts.CONTRACTS.values()))
        for contract in contracts.CONTRACTS:
            with self.subTest(contract):
                self.assertRegex(contract, r"^doku\.[a-z]+(-[a-z]+)*/[1-9][0-9]*$")
                self.assertNotRegex(contract, r"netbox|proxmox|bootstrap", "no tool name in a contract id")
                found = contracts.schema(contract)
                self.assertEqual(contracts.CONTRACTS[contract], contract.replace("doku.", "").replace("/", "-") + ".schema.json")
                self.assertEqual((found["$id"], found["title"]), (f"https://doku-lab.invalid/schemas/{contract}", contract))
                self.assertEqual(found["properties"]["schema"], {"const": contract})
                self.assertIn("schema", found["required"])
                open_nodes = [p for p, n in object_nodes(found) if n.get("additionalProperties") is not False]
                self.assertEqual(open_nodes, [], "closed: no unknown property anywhere")

    def test_each_fixture_is_valid_and_synthetic(self):
        """One valid document per contract and major (policy 4); no private identifier in a fixture or a schema
        (policy 5)."""
        for contract, name in FIXTURE_OF.items():
            with self.subTest(contract):
                document = json.loads((FIXTURES / name).read_text())
                self.assertEqual(contracts.errors(document, contract), [])
        for path in [*FIXTURES.glob("*.json"), *contracts.SCHEMAS.glob("*.json")]:
            with self.subTest(path.name):
                content = path.read_text()
                for address in re.findall(r"\b[0-9]{1,3}(?:\.[0-9]{1,3}){3}\b", content):
                    self.assertTrue(any(ipaddress.ip_address(address) in n for n in SYNTHETIC_NETS), address)
                for mac in re.findall(r"\b[0-9a-f]{2}(?::[0-9a-f]{2}){5}\b", content):
                    self.assertTrue(int(mac[:2], 16) & 2, f"{mac}: not locally administered")
                for value in strings(json.loads(content)):
                    host = value.strip().removeprefix("https://").split("/")[0]
                    if HOST_NAME.fullmatch(value.strip()) and host != "json-schema.org" and not CHECK_NAME.fullmatch(host):
                        self.assertTrue(host.endswith(RESERVED_DOMAINS), value)

    def test_another_major_is_refused_as_such(self):
        """Policy 1: a consumer refuses another major of the contract, before any other reason."""
        for contract, name in FIXTURE_OF.items():
            document = json.loads((FIXTURES / name).read_text())
            document["schema"] = contract.rsplit("/", 1)[0] + "/2"
            self.assertEqual(contracts.errors(document, contract),
                             [f"$.schema: {document['schema']} is another major of {contract.rsplit('/', 1)[0]}; "
                              f"this code reads {contract} only"])
            with self.assertRaisesRegex(Refused, "another major"):
                contracts.check(document, contract, "the document")



class DeploymentPlan(unittest.TestCase):
    def test_the_committed_fixture_is_what_the_generator_makes(self):
        made = text(fixture_plan())
        if os.environ.get(WRITE_ENV) == "1":
            (FIXTURES / "deployment-plan.json").write_text(made)
        self.assertEqual((FIXTURES / "deployment-plan.json").read_text(), made,
                         f"regenerate with {WRITE_ENV}=1 and review the difference")

    def test_the_generator_checks_what_it_emits(self):
        """A value outside the schema never leaves plan.build (policy 1): here an assistant pin with a space in it."""
        settings = copy.deepcopy(SETTINGS)
        settings["assistant"]["package_version"] = "9.2 14"
        document = fixture_input()
        with self.assertRaisesRegex(Refused, r"the plan is not a valid doku.deployment-plan/1:\n  \$.digests.assistant"):
            plan.build(document, rendered(document), cli.FIRST_BOOT.read_bytes(), settings, NOW)

    def test_the_iso_stage_reads_only_this_major(self):
        """plan.verify is the consumer: another major is refused as such, a plan outside the schema too, even with
        a digest that matches its content."""
        saved = json.loads((FIXTURES / "deployment-plan.json").read_text())
        self.assertEqual(plan.verify(copy.deepcopy(saved), saved, now=NOW), saved)
        other = dict(saved, schema="doku.deployment-plan/2")
        with self.assertRaisesRegex(Refused, "another major of doku.deployment-plan"):
            plan.verify(other, saved, now=NOW)
        for schema in ("doku.installation-plan/1", None):
            with self.assertRaisesRegex(Refused, "not a doku.deployment-plan/1: run the plan stage"):
                plan.verify(dict(saved, schema=schema), saved, now=NOW)
        extra = copy.deepcopy(saved)
        extra["bound"]["serial"] = "SYN-0001"
        with self.assertRaisesRegex(Refused, "altered after it was made"):
            plan.verify(extra, saved, now=NOW)
        sealed = copy.deepcopy(saved)
        sealed["created"] = "yesterday"  # outside the digest: only the schema sees it
        with self.assertRaisesRegex(Refused, r"the saved plan is not a valid doku.deployment-plan/1:\n  \$.created"):
            plan.verify(sealed, saved, now=NOW)


class InstallationResult(unittest.TestCase):
    def test_the_committed_fixture_is_what_the_producer_makes(self):
        made = text(fixture_result())
        if os.environ.get(WRITE_ENV) == "1":
            (FIXTURES / "installation-result.json").write_text(made)
        self.assertEqual((FIXTURES / "installation-result.json").read_text(), made,
                         f"regenerate with {WRITE_ENV}=1 and review the difference")

    def test_what_the_producer_makes(self):
        made, document, bound = fixture_result(), fixture_input(), fixture_plan()["bound"]
        self.assertEqual(made["status"], "passed")
        self.assertEqual(made["plan_digest"], fixture_plan()["digest"])
        self.assertEqual(made["device"], {"netbox_device_id": bound["netbox_device_id"], "asset_tag": bound["asset_tag"],
                                          "system_identity": bound["system_identity"]})
        self.assertEqual(made["installed"], {
            "hostname": "syn-pve-01.example.test", "release": document["os"]["release"], "proxmox_ve": "9.3.1",
            "address": document["network"]["address"], "management_mac": bound["management_mac"],
            "host_keys": [{"type": "ED25519", "bits": 256,
                           "fingerprint": INSTALLED["observed"]["host_keys"].split()[1]}],
            "cluster": "standalone"})
        self.assertEqual(made["first_boot"]["finished"], "2026-12-31T12:30:00Z")
        self.assertEqual([f["name"] for f in made["first_boot"]["facts"]],
                         ["hostname", "pveversion", "disks", "addresses", "host-keys", "root-login"])
        self.assertEqual([c["name"] for c in made["checks"]], sorted(installation_result.REQUIRED_CHECKS))
        self.assertEqual(made["verified"], "2026-12-31T13:00:00Z")

    def test_a_failed_check_is_a_failed_result(self):
        observed = dict(INSTALLED["observed"], sshd="permitrootlogin yes\npasswordauthentication yes\n")
        made = fixture_result(observed)
        self.assertEqual(made["status"], "failed")
        self.assertEqual([c["name"] for c in made["checks"] if not c["ok"]], ["installed.root_login"])
        self.assertEqual(installation_result.read(made), made, "a failed result is a valid one")

    def test_facts_not_given_are_null(self):
        """A report the installed system did not write, or wrote otherwise: null, never guessed, and still valid."""
        observed = dict(INSTALLED["observed"], report_hostname="", report_pveversion="pveversion: not found\n",
                        cluster="maybe\n", done="", status="", host_keys="garbage\n")
        made = fixture_result(observed)
        i = made["installed"]
        self.assertEqual((i["hostname"], i["proxmox_ve"], i["cluster"], i["host_keys"]), (None, None, None, []))
        self.assertEqual(made["first_boot"], {"finished": None, "facts": []})
        self.assertEqual(made["status"], "failed", "the first-boot and standalone checks fail with it")

    def test_the_producer_refuses(self):
        document = fixture_input()
        checks = installation_result.verification(document, INSTALLED["observed"], INSTALLED["pinned_host_key"])
        report = installation_result.report_of(INSTALLED["observed"])
        altered = fixture_plan()
        altered["bound"]["asset_tag"] = "SYN-ASSET-0002"
        other = copy.deepcopy(document)
        other["host"]["hostname"] = "syn-pve-02"
        incomplete = {k: v for k, v in checks.items() if k != "installed.secrets"}
        for plan_, document_, checks_, words in ((altered, document, checks, "altered"),
                                                 (fixture_plan(), other, checks, "not the one the plan was made from"),
                                                 (fixture_plan(), document, incomplete, "no installed.secrets"),
                                                 ({"schema": "x"}, document, checks, "altered or incomplete")):
            with self.subTest(words):
                with self.assertRaisesRegex(Refused, words):
                    installation_result.build(plan_, document_, report, checks_, verified=VERIFIED)

    def test_the_producer_checks_what_it_emits(self):
        """A value outside the schema never leaves the producer (policy 1)."""
        document = fixture_input()
        document["os"]["release"] = "nine"
        made = fixture_plan()
        made["digests"]["input"] = deployment_input.digest(document)
        made["digest"] = plan.plan_digest(made)
        checks = installation_result.verification(fixture_input(), INSTALLED["observed"], INSTALLED["pinned_host_key"])
        with self.assertRaisesRegex(Refused, r"not a valid doku.installation-result/1:\n  \$.installed.release"):
            installation_result.build(made, document, installation_result.report_of(INSTALLED["observed"]), checks,
                                      verified=VERIFIED)

    def test_the_consumer_reads(self):
        good = json.loads((FIXTURES / "installation-result.json").read_text())
        self.assertEqual(installation_result.read(copy.deepcopy(good)), good)
        unknown, lying, short, other = (copy.deepcopy(good) for _ in range(4))
        unknown["installed"]["serial"] = "x"
        lying["checks"][0]["ok"] = False
        short["checks"] = [c for c in short["checks"] if c["name"] != "installed.address"]
        other["schema"] = "doku.installation-result/2"
        for document, words in ((unknown, r"unknown key serial"), (lying, "says passed where its checks say failed"),
                                (short, "lacks the checks installed.address"), (other, "another major")):
            with self.subTest(words):
                with self.assertRaisesRegex(Refused, words):
                    installation_result.read(document)

    def test_summary(self):
        lines = installation_result.summary(fixture_result())
        self.assertTrue(lines[0].startswith("Installation result (doku.installation-result/1): passed, verified "
                                            "2026-12-31T13:00:00Z"), lines)
        self.assertIn("syn-pve-01.example.test, 192.0.2.10/24, Proxmox VE 9.3-1 (proxmox-ve 9.3.1), standalone", lines[1])
        self.assertTrue(lines[2].endswith("1 host key(s); every check passed"), lines)


if __name__ == "__main__":
    unittest.main()
