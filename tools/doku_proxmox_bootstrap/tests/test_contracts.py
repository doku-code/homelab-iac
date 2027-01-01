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
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

from doku_proxmox_bootstrap import (Refused, cli, contracts, deployment_input, installation_result,  # noqa: E402
                                    observation, plan)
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
    "doku.authorization-envelope/1": "authorization-envelope.json",
    "doku.first-boot-report/1": "first-boot-report.json",
    "doku.onsite-authorization/1": "onsite-authorization.json",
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
    return installation_result.build(fixture_plan(), document, observed, checks,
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
                self.assertEqual((found["$id"], found["title"]), (f"https://doku.invalid/schemas/{contract}", contract))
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



    def test_every_contract_has_its_fixture(self):
        """Review 1, finding 7: a contract cannot be registered without its one valid fixture."""
        self.assertEqual(sorted(FIXTURE_OF), sorted(contracts.CONTRACTS))

    def test_every_schema_node_uses_the_supported_keywords(self):
        """Review 1, finding 7: structure() refuses an unknown keyword only where a document reaches it; every node of
        every registered schema is walked here, so no schema file promises a check the validator does not make."""
        def nodes(node, path):
            yield path, node
            for key, child in node.get("properties", {}).items():
                yield from nodes(child, f"{path}.{key}")
            if isinstance(node.get("items"), dict):
                yield from nodes(node["items"], f"{path}[]")
        for contract in contracts.CONTRACTS:
            for path, node in nodes(contracts.schema(contract), contract):
                with self.subTest(path):
                    self.assertLessEqual(set(node), contracts.KNOWN)
                    for key in set(node) - {"properties", "items", "required", "enum", "type"}:
                        self.assertNotIsInstance(node[key], dict, f"{path}.{key}: a node this walk would not reach")

    def test_the_real_consumers_name_another_major(self):
        """Review 1, finding 4: observation.check and deployment_input.check name another major, not a mix of
        structural reasons."""
        seen = json.loads((FIXTURES / "hardware-observation.json").read_text())
        seen["schema"] = "doku.hardware-observation/2"
        with self.assertRaisesRegex(Refused, r"refused:\n  \$\.schema: doku\.hardware-observation/2 is another major"):
            observation.check(seen)
        document = json.loads((FIXTURES / "deployment-input.json").read_text())
        document["schema"] = "doku.deployment-input/2"
        with self.assertRaisesRegex(Refused, r"refused:\n  \$\.schema: doku\.deployment-input/2 is another major"):
            deployment_input.check(document, SETTINGS["deployment_profiles"], SETTINGS["iso"]["release"])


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
        report = INSTALLED["observed"]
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
        # Each check the verification must have made, named here (not read from REQUIRED_CHECKS, which could shrink).
        for name in ("installed.release", "installed.hostname", "installed.address", "installed.first_boot",
                     "installed.standalone", "installed.root_login", "installed.secrets", "installed.identity"):
            with self.subTest(missing=name):
                with self.assertRaisesRegex(Refused, f"no {name}"):
                    installation_result.build(fixture_plan(), document, report,
                                              {k: v for k, v in checks.items() if k != name}, verified=VERIFIED)

    def test_the_producer_checks_what_it_emits(self):
        """A value outside the schema never leaves the producer (policy 1)."""
        document = fixture_input()
        document["os"]["release"] = "nine"
        made = fixture_plan()
        made["digests"]["input"] = deployment_input.digest(document)
        made["digest"] = plan.plan_digest(made)
        checks = installation_result.verification(fixture_input(), INSTALLED["observed"], INSTALLED["pinned_host_key"])
        with self.assertRaisesRegex(Refused, r"not a valid doku.installation-result/1:\n  \$.installed.release"):
            installation_result.build(made, document, INSTALLED["observed"], checks,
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

    def test_the_machine_installed_is_the_plans(self):
        """Review 1, finding 2: installed.identity reads the management card and the firmware's identity on the installed
        system; a result of another machine, or of another plan's installation, is never passed."""
        ok = INSTALLED["observed"]
        for change, words in (({"system_uuid": "00000000-0000-4000-8000-0000000000ee\n"}, "system uuid differs"),
                              ({"system_serial": "SYN-SYS-0009\n"}, "system serial differs"),
                              ({"system_uuid": "", "system_serial": ""}, "system uuid differs"),
                              ({"addresses": ok["addresses"].replace("02:00:00:00:00:01", "02:00:00:00:00:99")},
                               "management card NOT found")):
            with self.subTest(words):
                made = fixture_result(dict(ok, **change))
                failed = [c for c in made["checks"] if not c["ok"]]
                self.assertEqual([c["name"] for c in failed], ["installed.identity"])
                self.assertIn(words, failed[0]["detail"])
                self.assertNotIn("SYN-SYS", failed[0]["detail"], "no serial in the detail")
                # Review 2, minor 2: the report prints every detail; the MAC stays in the result's own field.
                self.assertNotRegex(failed[0]["detail"], r"(?i)([0-9a-f]{2}:){5}[0-9a-f]{2}", "no MAC in the detail")
        passed = next(c for c in fixture_result()["checks"] if c["name"] == "installed.identity")
        self.assertEqual(passed["detail"], "management card found; system serial matches, system uuid matches")
        earlier = dict(ok, done="2026-12-31T11:49:59Z\n")  # the fixture plan is made at 12:00, CLOCK_SKEW is ten minutes
        with self.assertRaisesRegex(Refused, "before the plan was made"):
            fixture_result(earlier)
        self.assertEqual(fixture_result(dict(ok, done="2026-12-31T11:50:00Z\n"))["status"], "passed", "within the skew")

    def test_the_recorded_facts_are_the_checked_ones(self):
        """Review 1, finding 3: the report's hostname, proxmox-ve and done mark must be usable and agree with the live
        system, or their check fails; a passed result has no null fact."""
        ok = INSTALLED["observed"]
        for change, check in (({"report_hostname": "syn-pve-02.example.test\n"}, "installed.hostname"),
                              ({"report_hostname": "not a name\n"}, "installed.hostname"),
                              ({"report_pveversion": "proxmox-ve: 9.3.2 (running kernel: 6.17.2-1-pve)\n"}, "installed.release"),
                              ({"report_pveversion": ""}, "installed.release"),
                              ({"done": "yesterday\n"}, "installed.first_boot"),
                              # Review 2, minor 1: the pattern's shape, an impossible date: a failed result, not none.
                              ({"done": "2026-02-30T12:30:00Z\n"}, "installed.first_boot"),
                              ({"done": "2026-12-31T25:00:00Z\n"}, "installed.first_boot")):
            with self.subTest(change=change):
                made = fixture_result(dict(ok, **change))
                self.assertEqual([c["name"] for c in made["checks"] if not c["ok"]], [check])
                self.assertEqual(made["status"], "failed")
                if "done" in change:
                    self.assertIsNone(made["first_boot"]["finished"])
                    self.assertEqual(installation_result.read(made), made, "the result file is still written and read")
        good = fixture_result()
        self.assertEqual(installation_result.null_facts(good), [])
        for field, path in (("hostname", ("installed", "hostname")), ("finished", ("first_boot", "finished"))):
            with self.subTest(field):
                tampered = copy.deepcopy(good)
                tampered[path[0]][path[1]] = None
                with self.assertRaisesRegex(Refused, f"says passed with {path[0]}.{path[1]} unknown"):
                    installation_result.read(tampered)

    def test_a_detail_is_one_short_printable_line(self):
        """Review 1, finding 9: text from the installed system never reaches a report as control characters or pages."""
        self.assertEqual(installation_result.detail_text("a\x1b[2Jb\nc\u202ed"), "a?[2Jb c?d")
        self.assertEqual(len(installation_result.detail_text("x" * 5000)), installation_result.DETAIL_MAX)
        self.assertEqual(installation_result.detail_text(""), "(no detail)")
        observed = dict(INSTALLED["observed"], sshd="permitrootlogin yes\x1b]0;owned\x07\n" + "x" * 900)
        detail = next(c["detail"] for c in fixture_result(observed)["checks"] if c["name"] == "installed.root_login")
        self.assertEqual(contracts.errors(fixture_result(observed), "doku.installation-result/1"), [])
        self.assertLessEqual(len(detail), 200)
        self.assertNotRegex(detail, r"[\x00-\x1f\x7f]")

    def test_the_consumer_duties_beyond_the_schema(self):
        """Review 1, finding 6: the contradictory fixture (passed, with a failed check) is schema-valid: a copy of the
        schema alone accepts it, so the duties are stated in the schema's description and read() refuses it."""
        good = json.loads((FIXTURES / "installation-result.json").read_text())
        contradictory = copy.deepcopy(good)
        next(c for c in contradictory["checks"] if c["name"] == "installed.secrets")["ok"] = False
        made = text(contradictory)
        if os.environ.get(WRITE_ENV) == "1":
            (FIXTURES / "installation-result-contradictory.json").write_text(made)
        self.assertEqual((FIXTURES / "installation-result-contradictory.json").read_text(), made)
        self.assertEqual(contracts.errors(contradictory, "doku.installation-result/1"), [])
        with self.assertRaisesRegex(Refused, "says passed where its checks say failed"):
            installation_result.read(contradictory)
        description = contracts.schema("doku.installation-result/1")["description"]
        for name in installation_result.REQUIRED_CHECKS:
            self.assertIn(name, description)
        self.assertIn("passed exactly when every listed check is ok", description)

    def test_summary(self):
        lines = installation_result.summary(fixture_result())
        self.assertTrue(lines[0].startswith("Installation result (doku.installation-result/1): passed, verified "
                                            "2026-12-31T13:00:00Z"), lines)
        self.assertIn("syn-pve-01.example.test, 192.0.2.10/24, Proxmox VE 9.3-1 (proxmox-ve 9.3.1), standalone", lines[1])
        self.assertTrue(lines[2].endswith("1 host key(s); every check passed"), lines)


def produced_report():
    """What first-boot.sh's step 4 writes onto a stick from the installed-system fixture's first-boot report: the
    script's own step, run with the stand-ins of test_first_boot_stick."""
    import shutil
    import tempfile
    from test_first_boot_stick import World
    base = tempfile.mkdtemp(prefix="doku-contract-report-")
    try:
        world = World(base)
        data = world.stick()
        world.reports(installation_result.report_of(INSTALLED["observed"]))
        code, out, _ = world.run_step()
        (path,) = list((data / "results").iterdir())
        return json.loads(path.read_text())
    finally:
        shutil.rmtree(base)


class FirstBootReport(unittest.TestCase):
    """doku.first-boot-report/1 (#1236, comment 5493): produced by first-boot.sh onto the stick, read by
    installation_result.read_report; a claim the verification over SSH is compared with, never a proof."""
    def test_the_committed_fixture_is_what_the_producer_makes(self):
        made = text(produced_report())
        if os.environ.get(WRITE_ENV) == "1":
            (FIXTURES / "first-boot-report.json").write_text(made)
        self.assertEqual((FIXTURES / "first-boot-report.json").read_text(), made,
                         f"regenerate with {WRITE_ENV}=1 and review the difference")

    def test_the_six_entries_only(self):
        found = contracts.schema(installation_result.FIRST_BOOT_REPORT)
        self.assertEqual(sorted(found["properties"]), sorted(["schema", *installation_result.REPORT_ENTRIES]))
        self.assertEqual(sorted(found["required"]), sorted(found["properties"]))
        self.assertEqual(tuple(installation_result.REPORT_ENTRIES), tuple(installation_result.report_of(INSTALLED["observed"])))
        self.assertIn("A claim, not a proof", found["description"])
        document = json.loads((FIXTURES / "first-boot-report.json").read_text())
        for change, words in (({"serial": "SYN-SYS-0001"}, "unknown key serial"), ({"done": None}, "$.done: must be")):
            with self.subTest(words):
                with self.assertRaises(Refused) as caught:
                    installation_result.read_report({**document, **change})
                self.assertIn(words, str(caught.exception))
        missing = dict(document)
        del missing["host-keys"]
        with self.assertRaisesRegex(Refused, "host-keys is missing"):
            installation_result.read_report(missing)

    def test_the_consumer_reads_what_the_verification_reads(self):
        """read_report gives what report_of gives for the same installed system; build() refuses the claim itself
        (#1236 review 2, finding 5): a result is built from what SSH read, never from the stick's file."""
        path = FIXTURES / "first-boot-report.json"
        claimed = installation_result.read_report_file(path)
        self.assertEqual(claimed, installation_result.read_report(json.loads(path.read_text())))
        self.assertEqual(claimed, installation_result.report_of(INSTALLED["observed"]))
        document, observed = fixture_input(), INSTALLED["observed"]
        checks = installation_result.verification(document, observed, INSTALLED["pinned_host_key"])
        with self.assertRaisesRegex(Refused, "never from a report read off the stick"):
            installation_result.build(fixture_plan(), document, claimed, checks, verified=VERIFIED)
        with self.assertRaisesRegex(Refused, "never from a report read off the stick"):
            installation_result.build(fixture_plan(), document, {**claimed, **observed, "host_keys": None}, checks,
                                      verified=VERIFIED)
        self.assertEqual(installation_result.build(fixture_plan(), document, observed, checks, verified=VERIFIED),
                         fixture_result())

    def test_the_verification_compares_the_claim(self):
        """With the stick's report, the verification has one more check: passed when it agrees, failed with both values
        when it does not; the result then fails."""
        document, observed, key = fixture_input(), INSTALLED["observed"], INSTALLED["pinned_host_key"]
        claimed = installation_result.read_report_file(FIXTURES / "first-boot-report.json")
        checks = installation_result.verification(document, observed, key, claimed)
        self.assertTrue(checks["stick.report_agrees"]["ok"])
        made = installation_result.build(fixture_plan(), document, observed, checks, verified=VERIFIED)
        self.assertEqual(made["status"], "passed")
        forged = {**claimed, "hostname": "syn-pve-02.example.test\n"}
        checks = installation_result.verification(document, observed, key, forged)
        self.assertFalse(checks["stick.report_agrees"]["ok"])
        self.assertIn("hostname: stick 'syn-pve-02.example.test', SSH 'syn-pve-01.example.test'",
                      checks["stick.report_agrees"]["detail"])
        made = installation_result.build(fixture_plan(), document, observed, checks, verified=VERIFIED)
        self.assertEqual(made["status"], "failed")
        self.assertEqual(made["installed"]["hostname"], "syn-pve-01.example.test", "the facts are SSH's")
        self.assertNotIn("stick.report_agrees", installation_result.verification(document, observed, key))

    def test_the_stick_report_is_read_bounded(self):
        base = Path(tempfile.mkdtemp(prefix="doku-first-boot-report-"))
        self.addCleanup(shutil.rmtree, base)
        good = json.loads((FIXTURES / "first-boot-report.json").read_text())
        large = base / "large.json"
        large.write_text(json.dumps({**good, "pveversion": "x" * (installation_result.REPORT_FILE_MAX + 1)}))
        with self.assertRaisesRegex(Refused, "larger than"):
            installation_result.read_report_file(large)
        long_entry = base / "long.json"
        long_entry.write_text(json.dumps({**good, "pveversion": "x" * 65537}))
        with self.assertRaisesRegex(Refused, r"\$.pveversion: longer than 65536 characters"):
            installation_result.read_report_file(long_entry)
        (base / "link.json").symlink_to(FIXTURES / "first-boot-report.json")
        with self.assertRaisesRegex(Refused, "not readable"):
            installation_result.read_report_file(base / "link.json")
        (base / "dir.json").mkdir()
        with self.assertRaisesRegex(Refused, "not a regular file"):
            installation_result.read_report_file(base / "dir.json")
        (base / "bad.json").write_bytes(b"\xff{")
        with self.assertRaisesRegex(Refused, "not JSON"):
            installation_result.read_report_file(base / "bad.json")
        at_limit = base / "at-limit.json"
        at_limit.write_text(json.dumps({**good, "pveversion": "x" * 65536}))
        self.assertEqual(installation_result.read_report_file(at_limit)["pveversion"], "x" * 65536)

    def test_a_claim_compared_never_trusted(self):
        claimed = installation_result.read_report(json.loads((FIXTURES / "first-boot-report.json").read_text()))
        observed, key = INSTALLED["observed"], INSTALLED["pinned_host_key"]
        self.assertTrue(installation_result.claim_check(claimed, observed, key)["ok"])
        other = {**claimed, "hostname": "syn-pve-02.example.test\n"}
        found = installation_result.claim_check(other, observed, key)
        self.assertEqual((found["ok"], found["detail"]),
                         (False, "the stick's report differs: hostname: stick 'syn-pve-02.example.test', SSH "
                                 "'syn-pve-01.example.test'; it lists the pinned key"))
        line = "256 SHA256:" + "B" * 43 + " root@syn-pve-01 (ED25519)\n"
        forged = {**claimed, "host-keys": line}
        found = installation_result.claim_check(forged, {**observed, "host_keys": line}, key)
        self.assertFalse(found["ok"], "a report listing another key than SSH presented")
        self.assertIn("does NOT list the pinned key", found["detail"])
        self.assertNotIn("stick.report_agrees", installation_result.REQUIRED_CHECKS, "never one of the required checks")


if __name__ == "__main__":
    unittest.main()
