#!/usr/bin/env python3
"""The provisioning chain (#1152), offline, with the real code and the site's settings: the collector's fixture, the
deployment input made from it, its check, the answer and the plan, the iso stage's reading of the plan, the installed
system's verification and the installation result, each document checked against its contract at each edge.

The links through doku-netbox (the reader and reconciliation of the observation against its fake NetBox, the host
intent, the post-installation reconciliation of the result) come with the doku-netbox 0.5.0 pin (#786, #1153); until
then the input stage's stand-in is validation.vm_input, the input the installation run makes from an observation. No
network, no container, no device path; synthetic data only.
"""
import copy
import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "tools/doku_proxmox_bootstrap"
FIXTURES = PACKAGE / "tests/fixtures"
sys.path.insert(0, str(PACKAGE / "src"))

from doku_proxmox_bootstrap import (Refused, answer, cli, contracts, deployment_input, installation_result,  # noqa: E402
                                    observation, plan, validation)

SETTINGS = cli.load_settings(ROOT / "services/proxmox-install/settings.yaml")
NOW = datetime.datetime(2026, 12, 31, 1, 0, tzinfo=datetime.timezone.utc)
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBUf1ruXR9sLSYBA2pyzXqGjJKXUfwrqKX1HGJUdb7oP syn-controller"
# The installed system's host key, pinned before the connection (the installed-system fixture's synthetic key).
HOST_KEY = json.loads((FIXTURES / "installed-system.json").read_text())["pinned_host_key"]


def edge(document, contract, what):
    """What a producer emits is what its consumer reads: both check it against the one authoritative schema."""
    assert contracts.errors(document, contract) == [], (what, contracts.errors(document, contract))
    return contracts.check(json.loads(json.dumps(document)), contract, what)


def installed(document, seen):
    """What the installed system shows over SSH, for the chain's input (the installed-system fixture's form): the
    machine of the observation `seen`, its management card and its firmware's identity."""
    host, net = document["host"], document["network"]
    (card,) = [i["mac"] for i in net["interfaces"] if i["management"]]
    system = seen["identity"]["system"]
    fqdn = f"{host['hostname']}.{host['domain']}"
    major, minor = document["os"]["release"].split("-")[0].split(".")
    pve = f"proxmox-ve: {major}.{minor}.1 (running kernel: 6.17.2-1-pve)\n"
    address, prefix = net["address"].split("/")
    status = "".join(f"{fact} 0\n" for fact in validation.FIRST_BOOT_FACTS)
    return {
        "hostname": fqdn + "\n", "pveversion": pve, "report_hostname": fqdn + "\n", "report_pveversion": pve,
        "addresses": json.dumps([{"ifname": "vmbr0", "address": card, "addr_info": [{"family": "inet", "local": address,
                                                                                     "prefixlen": int(prefix)}]}]),
        "system_uuid": system["uuid"] + "\n", "system_serial": system["serial"] + "\n",
        "sshd": "permitrootlogin prohibit-password\npasswordauthentication yes\n", "corosync": "absent\n",
        "status": status, "done": "2026-12-31T01:40:00Z\n", "cluster": "standalone\n",
        "host_keys": f"256 {validation.fingerprint(HOST_KEY)} root@{host['hostname']} (ED25519)\n",
        "keys": "/etc/ssh/ssh_host_ed25519_key\nDOKU-SCAN-EXIT 0\n", "passwords": "DOKU-SCAN-EXIT 1\n",
    }


def main():
    # 1. The collector's observation (its fixture is the collector's output for the synthetic machine, kept so by the
    # package's tests): the input stage's and doku-netbox's input.
    seen = edge(json.loads((FIXTURES / "hardware-observation.json").read_text()), "doku.hardware-observation/1",
                "the observation")
    observation.usable(seen)

    # 2. The deployment input made from it (the input stage's stand-in), and the generator's check of it.
    made = validation.vm_input(seen, name="syn-chain-01", target_serial="SYN-DISK-0002", address="192.0.2.80/24",
                               gateway="192.0.2.1", dns="192.0.2.53", domain="example.test", ssh_public_keys=[KEY],
                               release=SETTINGS["iso"]["release"], password_key="DOKU_CHAIN_ROOT_PASSWORD", device_id=9101,
                               last_updated="2026-12-31T00:20:00Z", profile="validation")
    document = deployment_input.check(edge(made, "doku.deployment-input/1", "the deployment input"),
                                      SETTINGS["deployment_profiles"], SETTINGS["iso"]["release"])
    assert document["source"]["observation"]["sha256"] == observation.digest(seen), "the input names its observation"

    # 3. The answer and the plan, made by the generator with the site's pins; the iso stage's reading of the plan.
    hashed = f"$6${answer.salt(document)}$" + "a" * 86  # a well-formed crypt string: openssl is not run here
    profile = SETTINGS["deployment_profiles"][document["profile"]]
    text = answer.render(document, profile, hashed)
    made_plan = plan.build(document, text, cli.FIRST_BOOT.read_bytes(), SETTINGS, NOW)
    saved = edge(made_plan, "doku.deployment-plan/1", "the plan")
    assert plan.verify(saved, plan.build(document, text, cli.FIRST_BOOT.read_bytes(), SETTINGS, NOW), now=NOW) == saved
    assert saved["bound"]["target_disks"] == [{"property": "ID_SERIAL", "value": "SYN_SATA_1000_SYN-DISK-0002"}]
    assert saved["bound"]["netbox_device_id"] == 9101

    # 4. The installed system's verification and the installation result, bound to the plan and the device.
    observed = installed(document, seen)
    checks = installation_result.verification(document, observed, HOST_KEY)
    result = installation_result.build(saved, document, installation_result.report_of(observed), checks,
                                       verified=NOW + datetime.timedelta(hours=1))
    read = installation_result.read(edge(result, "doku.installation-result/1", "the installation result"))
    assert read["status"] == "passed", [c for c in read["checks"] if not c["ok"]]
    # The installed system is the observed machine: its card and its firmware's identity, carried from the observation
    # through the input and the plan's binding (#1152, review 1 finding 2).
    assert {c["name"]: c["ok"] for c in read["checks"]}.get("installed.identity") is True, read["checks"]
    assert read["device"]["system_identity"] == {"system_uuid": seen["identity"]["system"]["uuid"],
                                                 "system_serial": seen["identity"]["system"]["serial"]}, read["device"]
    assert read["plan_digest"] == saved["digest"] and read["device"]["netbox_device_id"] == 9101
    assert read["device"]["system_identity"] == saved["bound"]["system_identity"] == observation.identity(seen)
    assert read["installed"]["management_mac"] == "02:00:00:00:10:01" and read["installed"]["address"] == "192.0.2.80/24"

    # 5. Each real consumer refuses another major as such, and a document of another link of the chain.
    consumers = {
        "doku.hardware-observation/1": (seen, observation.check),
        "doku.deployment-input/1": (made, lambda d: deployment_input.check(d, SETTINGS["deployment_profiles"], SETTINGS["iso"]["release"])),
        "doku.deployment-plan/1": (saved, lambda d: plan.verify(d, saved, now=NOW)),
        "doku.installation-result/1": (result, installation_result.read),
    }
    for contract, (document_, consume) in consumers.items():
        other = copy.deepcopy(document_)
        other["schema"] = contract.rsplit("/", 1)[0] + "/2"
        for wrong, words in ((other, "another major"), (result if document_ is not result else saved, "")):
            try:
                consume(copy.deepcopy(wrong))
            except Refused as refused:
                assert words in str(refused), (contract, wrong["schema"], str(refused))
                continue
            raise AssertionError(f"the consumer of {contract} read {wrong['schema']}")
    print("provisioning-chain: PASS: observation → deployment input → plan → iso stage's reading → installation result, "
          "each edge checked against its contract; the doku-netbox links come with the 0.5.0 pin (#786)")


if __name__ == "__main__":
    main()
