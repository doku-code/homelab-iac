#!/usr/bin/env python3
"""The provisioning chain (#1152), offline, with the real code and the site's settings: the collector's fixture, the
deployment input made from it, its check, the answer and the plan, the iso stage's reading of the plan, the installed
system's verification and the installation result, each document checked against its contract at each edge.

The links through doku-netbox, pinned in requirements-doku.txt (0.8.0, #1296), run against an in-memory NetBox:
- doku-netbox reads the collector's observation and reconciles it into the planned device (bound explicitly, then by
  its serial);
- the device's address is reserved and it is staged;
- the installation result is reconciled: passed plans nothing, failed moves the device to failed, a result made for
  another machine is a conflict.
The host intent link waits for its consumer, the input stage that builds the deployment input from it (#1137); until
then the input stage's stand-in is validation.vm_input, the input the installation run makes from an observation. No
network, no container, no device path; synthetic data only.
"""
import copy
import datetime
import ipaddress
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "tools/doku_proxmox_bootstrap"
FIXTURES = PACKAGE / "tests/fixtures"
sys.path.insert(0, str(PACKAGE / "src"))

from doku_proxmox_bootstrap import (Refused, answer, cli, contracts, deployment_input, installation_result,  # noqa: E402
                                    observation, plan, validation)
from doku_netbox.hardware import load_observation, reconcile_observation  # noqa: E402
from doku_netbox.hosts import apply_host_plan, plan_reservation, plan_state  # noqa: E402
from doku_netbox.installation import reconcile_installation  # noqa: E402

SETTINGS = cli.load_settings(ROOT / "services/proxmox-install/settings.yaml")
NOW = datetime.datetime(2026, 12, 31, 1, 0, tzinfo=datetime.timezone.utc)
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBUf1ruXR9sLSYBA2pyzXqGjJKXUfwrqKX1HGJUdb7oP syn-controller"
# The installed system's host key, pinned before the connection (the installed-system fixture's synthetic key).
HOST_KEY = json.loads((FIXTURES / "installed-system.json").read_text())["pinned_host_key"]


class NetBox:
    """NetBox as doku-netbox reads and writes it, in memory: lists filtered on the fields the package asks for (an
    `x_id` filter on the field `x`; a hardware or IP address by its interface), creates and updates; no delete."""

    url = "https://netbox.example.test"

    def __init__(self, first_id):
        self.objects, self.next_id = {}, first_id

    def list(self, path, query=None):
        def matches(item):
            for key, value in (query or {}).items():
                if path in ("dcim/mac-addresses", "ipam/ip-addresses") and key == "interface_id":
                    if (item.get("assigned_object_type"), item.get("assigned_object_id")) != ("dcim.interface", value):
                        return False
                elif path in ("dcim/mac-addresses", "ipam/ip-addresses") and key == "device_id":
                    ports = {i["id"] for i in self.objects.get("dcim/interfaces", []) if i.get("device") == value}
                    if item.get("assigned_object_id") not in ports:
                        return False
                elif path == "ipam/ip-addresses" and key == "address" and "/" not in str(value):
                    if ipaddress.ip_interface(item["address"]).ip != ipaddress.ip_address(value):
                        return False
                elif (item.get(key[:-3]) if key.endswith("_id") and key != "id" else item.get(key)) != value:
                    return False
            return True
        return [copy.deepcopy(item) for item in self.objects.get(path, []) if matches(item)]

    def create(self, path, body):
        item = {"id": self.next_id, **copy.deepcopy(body)}
        self.next_id += 1
        self.objects.setdefault(path, []).append(item)
        return copy.deepcopy(item)

    def update(self, path, object_id, body):
        item = next(i for i in self.objects[path] if i["id"] == object_id)
        item.update(copy.deepcopy(body))
        return copy.deepcopy(item)

    def device(self, name):
        (found,) = [d for d in self.objects["dcim/devices"] if d["name"] == name]
        return found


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

    # 1b. doku-netbox reads the same document (its copy of the schema) and reconciles it into the planned device: the
    # device the operator declared holds no identity yet, so the first binding is explicit; then its serial binds it.
    netbox = NetBox(first_id=9101)
    # The asset tag is a person's entry in NetBox (ADR-034); the deployment input names the same one.
    device = netbox.create("dcim/devices", {"name": "syn-chain-01", "status": "planned", "site": None, "device_type": None,
                                            "asset_tag": "VALIDATION-syn-chain-01"})
    site, model = netbox.create("dcim/sites", {"slug": "syn"}), netbox.create("dcim/device-types", {"slug": "syn-box", "model": "SYN Box 1"})
    netbox.update("dcim/devices", device["id"], {"site": site["id"], "device_type": model["id"]})
    load_observation(json.loads(json.dumps(seen)))
    first = reconcile_observation(netbox, seen, device="syn-chain-01", netbox_url=netbox.url)
    assert first.bound_by == "explicit" and not first.plan.conflicts, [c.line() for c in first.plan.conflicts]
    apply_host_plan(first.plan, netbox)
    assert netbox.device("syn-chain-01")["serial"] == seen["identity"]["system"]["serial"]
    again = reconcile_observation(netbox, seen, netbox_url=netbox.url)
    assert again.bound_by == "serial" and not again.plan.operations and not again.plan.conflicts, "the second reading changes nothing"
    # The management address reserved on the observed card's port, the device staged for its installation.
    netbox.create("ipam/prefixes", {"prefix": "192.0.2.0/24", "status": "active"})
    (card,) = [n["name_kernel"] for n in seen["network"] if n["mac_permanent"] == "02:00:00:00:10:01"]
    apply_host_plan(plan_reservation(netbox, "syn-chain-01", card, "192.0.2.80/24"), netbox)
    apply_host_plan(plan_state(netbox, "syn-chain-01", "staged", "planned"), netbox)
    assert netbox.device("syn-chain-01")["id"] == 9101 and netbox.device("syn-chain-01")["status"] == "staged"

    # 2. The deployment input made from it (the input stage's stand-in), and the generator's check of it.
    made = validation.vm_input(seen, name="syn-chain-01", target_serial="SYN-DISK-0002", address="192.0.2.80/24",
                               gateway="192.0.2.1", dns="192.0.2.53", domain="example.test", ssh_public_keys=[KEY],
                               release=SETTINGS["iso"]["release"], password_key="DOKU_CHAIN_ROOT_PASSWORD", device_id=9101,
                               last_updated="2026-12-31T00:20:00Z", profile="validation")
    document = deployment_input.check(edge(made, "doku.deployment-input/1", "the deployment input"),
                                      SETTINGS["deployment_profiles"], SETTINGS["iso"]["release"])
    assert document["source"]["observation"]["sha256"] == observation.digest(seen), "the input names its observation"
    assert document["target"]["asset_tag"] == netbox.device("syn-chain-01")["asset_tag"], "the input names the NetBox device's asset"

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
    result = installation_result.build(saved, document, observed, checks,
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

    # 4b. doku-netbox reconciles the result into the device it was made for: passed fills the empty SSH host key and nothing
    # else (#1296; activation is the operator's state move); failed moves it out of staged; a result of another machine is a conflict, nothing planned.
    passed = reconcile_installation(netbox, json.loads(json.dumps(result)), netbox_url=netbox.url)
    assert [o.display for o in passed.operations] == ["create  custom field ssh_host_key",
                                                      "update  device syn-chain-01: ssh_host_key: filled"], [o.display for o in passed.operations]
    assert not passed.conflicts, [c.line() for c in passed.conflicts]
    assert any("installation result passed" in line for line in passed.review), passed.review
    failed = copy.deepcopy(result)
    failed["status"] = "failed"
    next(c for c in failed["checks"] if c["name"] == "installed.identity")["ok"] = False
    moved = reconcile_installation(netbox, failed, netbox_url=netbox.url)
    assert [o.display for o in moved.operations] == ["update  device syn-chain-01: status: 'staged' -> 'failed'"], \
        [o.display for o in moved.operations]
    other = copy.deepcopy(result)
    other["device"]["system_identity"]["system_serial"] = "SYN-SYS-0999"
    contradicted = reconcile_installation(netbox, other, netbox_url=netbox.url)
    assert contradicted.conflicts and not contradicted.operations, [o.display for o in contradicted.operations]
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
          "each edge checked against its contract; the pinned doku-netbox reads the observation and the result (the host "
          "intent waits for the input stage, #1137)")


if __name__ == "__main__":
    main()
