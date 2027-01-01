#!/usr/bin/env python3
"""Offline checks of scripts/proxmox-install-onsite.py (#1236, the on-site stick for named hosts).

Synthetic values only: an inventory of documentation addresses (192.0.2.0/24) and made-up names, a fake NetBox, a
network that answers nothing (or something, for the refusal), a secret runner that sets a throw-away password in
this process only. The package's onsite-bundle stage runs for real in both steps; the release and media-stick stages
(a container engine, the pinned images) are stand-ins that record their arguments and write a small image. The real
inventory is read once, for what it declares about the named hosts (addresses, profiles), with a fake NetBox record.
"""
import contextlib
import copy
import io
import json
import os
import re
import runpy
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
ns = runpy.run_path(str(ROOT / "scripts/proxmox-install-onsite.py"), run_name="onsite")
Refused = ns["Refused"]
PASSWORD = "synthetic-throwaway-password-0001"
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFNZTlRIRVRJQy1QVUJMSUMtS0VZLTAwMDEwMDAwMDAw synthetic"

INVENTORY = {
    "site": {"name": "syn-site", "slug": "syn-site"},
    "sources": {"syn-cluster": {"endpoint": "https://192.0.2.250:8006", "cluster": "syn-cluster"}},
    "devices": [
        {"name": "syn-rack", "renamed_from": "syn-old", "retired_in": "#9001", "lifecycle": True,
         "type": "beelink-mini-s", "cluster": None,
         "ports": [{"name": "vmbr0", "type": "bridge", "address": "192.0.2.12/24", "primary": True}]},
        {"name": "syn-node-01", "lifecycle": True, "type": "lenovo-thinkstation-p340-tiny"},
        {"name": "syn-node-02", "lifecycle": True, "type": "lenovo-thinkstation-p340-tiny"},
        {"name": "syn-live", "type": "lenovo-thinkstation-p340-tiny", "cluster": "syn-cluster", "facts": "192.0.2.30"},
        {"name": "syn-odd", "type": "unknown-type", "ports": [{"name": "vmbr0", "address": "192.0.2.13/24", "primary": True}]},
    ],
    "addresses": [
        {"address": "192.0.2.17/24", "status": "reserved", "reserved_for": "syn-node-01", "description": "synthetic"},
        {"address": "198.51.100.18/24", "status": "reserved", "reserved_for": "syn-node-02", "description": "synthetic"},
    ],
    "config_contexts": [
        {"name": "site-network", "sites": ["syn-site"],
         "data": {"network": {"prefix": "192.0.2.0/24", "gateway": "192.0.2.1", "dns_servers": ["192.0.2.53"],
                              "domain": "example.test"}}},
    ],
}


class NetBox:
    def __init__(self, records=None, ips=()):
        self.records = records if records is not None else {
            name: {"id": 900 + i, "name": name, "last_updated": "2026-12-31T05:46:12.345678Z",
                   "status": {"value": "planned"}, "asset_tag": f"SYN-{i:04d}", "cluster": None}
            for i, name in enumerate(("syn-rack", "syn-node-01", "syn-node-02", "syn-live", "syn-odd",
                                      "pve-rack", "pve-k3s-01"), 1)}
        self.asked, self.ips = [], list(ips)  # the IP records (ipam/ip-addresses), none by default

    def list(self, path, query):
        if path == "ipam/ip-addresses":  # NetBox's address filter: the host part, whatever the mask
            return [copy.deepcopy(r) for r in self.ips if r["address"].split("/")[0] == query["address"]]
        assert path == "dcim/devices", path
        self.asked.append(query["name"])
        return [copy.deepcopy(self.records[query["name"]])] if query["name"] in self.records else []


class Args:
    def __init__(self, devices, **given):
        self.devices = devices
        self.decision = "#1236 comment 5546"
        self.valid_hours = 24
        self.authorized = []
        self.country, self.timezone, self.keyboard = "xx", "Etc/Synthetic", "xx"
        self.name = "onsite-stick"
        self.download = False
        self.__dict__.update(given)


@contextlib.contextmanager
def world(inventory=INVENTORY):
    """The script's module globals pointed at a private directory: a synthetic inventory and key list, the work
    directory, fake cached images; the package stages it calls, partly stood in for."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "inventory.yaml").write_text(yaml.safe_dump(inventory))
        (tmp / "keys").mkdir()
        (tmp / "keys/syn.pub").write_text(KEY + "\n")
        (tmp / "trusted.yml").write_text(yaml.safe_dump({"agent_compute_authorized_keys": ["syn.pub"]}))
        (tmp / "iso.iso").write_bytes(b"i" * 4096)
        (tmp / "live.iso").write_bytes(b"l" * 4096)
        saved = {k: ns[k] for k in ("INVENTORY", "KEYS", "TRUSTED", "WORK")}
        ns["run"].__globals__.update(INVENTORY=tmp / "inventory.yaml", KEYS=tmp / "keys", TRUSTED=tmp / "trusted.yml",
                                     WORK=tmp / "work")
        real_main = ns["bootstrap"].main
        calls = []

        def main(argv):
            calls.append(list(argv))
            if argv[0] == "release":
                Path(argv[argv.index("--workdir") + 1], "release").mkdir(exist_ok=True)
                return 0
            if argv[0] == "media-stick":
                work = Path(argv[argv.index("--workdir") + 1])
                bundles = [Path(argv[i + 1]) for i, a in enumerate(argv) if a == "--bundle"]
                for b in bundles:  # what the real stage checks first: each bundle whole
                    assert sorted(p.name for p in b.iterdir()) == ["envelope.json", "password.crypt", "settings.json"]
                (work / f"{argv[argv.index('--name') + 1]}.img").write_bytes(b"stick" * 100)
                return 0
            return real_main(argv)
        ns["bootstrap"].main = main
        helpers = {"install": type("H", (), {"source_iso": staticmethod(lambda s, d: tmp / "iso.iso"),
                                             "live_iso": staticmethod(lambda s, d: tmp / "live.iso")})}
        try:
            yield tmp, calls, helpers
        finally:
            ns["bootstrap"].main = real_main
            ns["run"].__globals__.update(saved)


def secret_runner(calls):
    """scripts/secrets.py run /hosts/<device> -- <the package>: the inner command run here, the password set in this
    process's environment for its duration only (the real runner sets it in the child's)."""
    def run(argv, env, cwd):
        calls.append((argv, env))
        inner = argv[argv.index("--") + 1:]
        assert inner[1:4] == ["-P", "-m", "doku_proxmox_bootstrap"], inner
        os.environ["PROXMOX_ROOT_PASSWORD"] = PASSWORD
        try:
            code = ns["bootstrap"].main(inner[4:])
        finally:
            del os.environ["PROXMOX_ROOT_PASSWORD"]
        return type("Done", (), {"returncode": code})()
    return run


def quiet(fn, *args, **kwargs):
    out = io.StringIO()
    lines = []
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        result = fn(*args, out=lines.append, **kwargs)
    return result, lines, out.getvalue()


def silent(_address):
    return []


def test_the_intents_come_from_the_declaration_and_the_record():
    with world() as (tmp, calls, helpers):
        api = NetBox()
        quiet(ns["run"], Args(["syn-rack", "syn-node-01"]), api, helpers, probe=silent)
        rack = json.loads((tmp / "work/intents/syn-rack.json").read_text())
        node = json.loads((tmp / "work/intents/syn-node-01.json").read_text())
        assert (tmp / "work/intents/syn-rack.json").stat().st_mode & 0o777 == 0o600
        assert rack["network"] == {"address": "192.0.2.12/24", "gateway": "192.0.2.1", "dns": "192.0.2.53"}
        assert node["network"]["address"] == "192.0.2.17/24"
        assert rack["host"]["domain"] == node["host"]["domain"] == "example.test"
        assert rack["host"]["hostname"] == "syn-rack" and rack["host"]["mailto"] == "root@example.test"
        assert (rack["profile"], node["profile"]) == ("rack-utility", "cluster-member")
        assert rack["target"]["intended_cluster"] is None and node["target"]["intended_cluster"] == "syn-cluster"
        assert rack["target"]["kind"] == "repurposed"
        assert rack["target"]["previous"] == {"name": "syn-old", "retired": True, "work_package": "#9001"}
        assert node["target"]["kind"] == "new" and node["target"]["previous"] is None
        assert rack["source"]["netbox"] == {"device_id": 901, "last_updated": "2026-12-31T05:46:12.345678Z"}
        assert rack["target"]["asset_tag"] == "SYN-0001" and rack["target"]["lifecycle"] == "planned"
        assert rack["ssh_public_keys"] == [KEY]
        assert rack["secrets"]["root_password"] == {"store": "phase", "path": "/hosts/syn-rack",
                                                    "key": "PROXMOX_ROOT_PASSWORD"}
        for intent in (rack, node):  # no hardware identity at all
            assert "identity" not in intent["target"] and "observation" not in intent["source"]
            assert "interfaces" not in intent["network"] and "disks" not in intent
            assert PASSWORD not in json.dumps(intent)


def test_the_first_run_prints_each_digest_and_writes_nothing_usable():
    with world() as (tmp, calls, helpers):
        result, lines, printed = quiet(ns["run"], Args(["syn-rack", "syn-node-01"]), NetBox(), helpers, probe=silent)
        assert result is None
        assert [c[0] for c in calls] == ["onsite-bundle", "onsite-bundle"]
        assert all("--authorized-digest" not in c for c in calls)
        assert len(re.findall(r"authorization digest [0-9a-f]{64}", printed)) == 2
        assert printed.count("MAY BE ERASED") == 2
        assert not (tmp / "work/bundle/syn-rack").exists() and not list((tmp / "work").glob("*.img"))
        assert sorted(p.name for p in (tmp / "work/onsite").iterdir()) == ["syn-node-01-pending.json",
                                                                           "syn-rack-pending.json"]
        assert "PROXMOX_ONSITE_DIGESTS='syn-rack=<digest> syn-node-01=<digest>'" in lines[-1]


def digests(printed):
    return re.findall(r"authorization digest ([0-9a-f]{64})", printed)


def test_the_second_run_makes_the_bundles_and_one_stick():
    with world() as (tmp, calls, helpers):
        devices = ["syn-rack", "syn-node-01"]
        _, _, printed = quiet(ns["run"], Args(devices), NetBox(), helpers, probe=silent)
        pairs = [f"{d}={g}" for d, g in zip(devices, digests(printed))]
        runs = []
        os.environ["NETBOX_READ_TOKEN"] = "synthetic-netbox-token"
        try:
            image, lines, printed = quiet(ns["run"], Args(devices, authorized=pairs), NetBox(), helpers,
                                          run_command=secret_runner(runs), probe=silent)
        finally:
            del os.environ["NETBOX_READ_TOKEN"]
        assert [r[0][r[0].index("run") + 1] for r in runs] == ["/hosts/syn-rack", "/hosts/syn-node-01"]
        assert all(r[0][1].endswith("scripts/secrets.py") for r in runs)
        assert all("NETBOX_READ_TOKEN" not in env and env["PYTHONPATH"].endswith("tools/doku_proxmox_bootstrap/src")
                   for _, env in runs)
        # the release first (review 5565, W1), then the bundles, then the stick
        assert [c[0] for c in calls[2:]] == ["release", "onsite-bundle", "onsite-bundle", "media-stick"]
        assert all("--keep-pending" in r[0] for r in runs)
        stick = calls[-1]
        assert [Path(stick[i + 1]).name for i, a in enumerate(stick) if a == "--bundle"] == devices
        assert image == tmp / "work/onsite-stick.img" and image.stat().st_mode & 0o777 == 0o600
        assert re.search(r"onsite-stick\.img: 500 bytes, sha256 [0-9a-f]{64}, mode 0600; on-site bundles "
                         r"syn-rack, syn-node-01; valid until \S+Z \(the earliest\)", lines[-2]), lines[-2]
        assert not (tmp / "work/bundle/syn-rack").exists() and not (tmp / "work/bundle/syn-node-01").exists()
        assert PASSWORD not in printed + "".join(lines)
        assert not list((tmp / "work/onsite").iterdir())  # both pending authorizations consumed, once the image exists


def test_a_reused_release_is_not_built_again():
    with world() as (tmp, calls, helpers):
        _, _, printed = quiet(ns["run"], Args(["syn-rack"]), NetBox(), helpers, probe=silent)
        saved = ns["sticks"].check_release
        ns["sticks"].check_release = lambda *a: {}
        try:
            quiet(ns["run"], Args(["syn-rack"], authorized=[f"syn-rack={digests(printed)[0]}"]), NetBox(), helpers,
                  run_command=secret_runner([]), probe=silent)
        finally:
            ns["sticks"].check_release = saved
        assert "release" not in [c[0] for c in calls]


def refusal(args, api=None, inventory=INVENTORY, probe=silent, **kw):
    with world(inventory) as (tmp, calls, helpers):
        try:
            quiet(ns["run"], args, api or NetBox(), helpers, probe=probe, **kw)
        except (Refused, ns["bootstrap"].Refused) as error:
            assert not (tmp / "work/bundle").exists() or not list((tmp / "work/bundle").iterdir())
            return str(error)
    raise AssertionError("not refused")


def test_refusals():
    assert "answers on the network (tcp 22)" in refusal(Args(["syn-node-01"]), probe=lambda a: ["tcp 22"])
    assert "declares it in use (a cluster, a facts address)" in refusal(Args(["syn-live"]))
    assert "hardware profile of syn-odd's type unknown-type: 0 found" in refusal(Args(["syn-odd"]))
    assert "not in the site's prefix" in refusal(Args(["syn-node-02"]))
    assert "management address" in refusal(Args(["syn-nobody"]), inventory={
        **INVENTORY, "devices": INVENTORY["devices"] + [{"name": "syn-nobody", "type": "beelink-mini-s"}]})
    both = copy.deepcopy(INVENTORY)
    both["addresses"].append({"address": "192.0.2.40/24", "status": "reserved", "reserved_for": "syn-rack"})
    assert "both name it" in refusal(Args(["syn-rack"]), inventory=both)
    unretired = copy.deepcopy(INVENTORY)
    del unretired["devices"][0]["retired_in"]
    assert "whose retirement no work package records" in refusal(Args(["syn-rack"]), inventory=unretired)
    records = NetBox().records
    del records["syn-rack"]
    assert "the repurpose plan is applied first" in refusal(Args(["syn-rack"]), api=NetBox(records))
    records = NetBox().records
    records["syn-node-01"]["asset_tag"] = None
    assert "no asset tag" in refusal(Args(["syn-node-01"]), api=NetBox(records))
    records = NetBox().records
    records["syn-node-01"]["status"] = {"value": "active"}
    assert "only a planned or staged device" in refusal(Args(["syn-node-01"]), api=NetBox(records))
    records = NetBox().records
    records["syn-node-01"]["cluster"] = {"id": 1, "name": "syn-cluster"}
    assert "cluster member" in refusal(Args(["syn-node-01"]), api=NetBox(records))
    two = copy.deepcopy(INVENTORY)
    two["config_contexts"][0]["data"]["network"]["dns_servers"].append("192.0.2.54")
    assert "2 DNS servers" in refusal(Args(["syn-rack"]), inventory=two)
    assert "a digest for every device or none" in refusal(
        Args(["syn-rack", "syn-node-01"], authorized=["syn-rack=" + "a" * 64]))
    assert "DEVICE=DIGEST" in refusal(Args(["syn-rack"], authorized=["syn-rack=short"]))
    assert "once" in refusal(Args(["syn-rack", "syn-rack"]))
    assert "once for each device" in refusal(Args(["syn-rack"], authorized=["syn-rack=" + "a" * 64,
                                                                           "syn-rack=" + "b" * 64]))  # W5


def test_a_failure_costs_no_authorization_and_leaves_no_crypt():
    """Review 5565: W1, a failed release or stick keeps every pending authorization (the same digests work again);
    W4, a bundle stage that fails after writing its files leaves no bundle; W2, a new first run removes an earlier
    image of ours."""
    for failing in ("release", "media-stick", "bundle"):
        with world() as (tmp, calls, helpers):
            devices = ["syn-rack", "syn-node-01"]
            _, _, printed = quiet(ns["run"], Args(devices), NetBox(), helpers, probe=silent)
            pairs = [f"{d}={g}" for d, g in zip(devices, digests(printed))]
            real_main = ns["bootstrap"].main

            def main(argv):
                if argv[0] == failing:
                    return 1
                code = real_main(argv)
                if failing == "bundle" and argv[0] == "onsite-bundle" and "--authorized-digest" in argv \
                        and "syn-node-01" in argv[argv.index("--intent") + 1]:
                    return 1  # its files written, then a failure
                return code
            ns["bootstrap"].main = main
            try:
                quiet(ns["run"], Args(devices, authorized=pairs), NetBox(), helpers, run_command=secret_runner([]),
                      probe=silent)
                raise AssertionError("not refused")
            except Refused as error:
                assert "no stick made" in str(error) or "was refused" in str(error), error
            finally:
                ns["bootstrap"].main = real_main
            pending = sorted(p.name for p in (tmp / "work/onsite").iterdir())
            assert pending == ["syn-node-01-pending.json", "syn-rack-pending.json"], (failing, pending)
            assert not (tmp / "work/bundle").exists() or not list((tmp / "work/bundle").iterdir()), failing
            if failing == "release":
                assert "onsite-bundle" not in [c[0] for c in calls[2:]], "no bundle before the release"
            image, _, _ = quiet(ns["run"], Args(devices, authorized=pairs), NetBox(), helpers,
                                run_command=secret_runner([]), probe=silent)
            assert image.is_file(), "the same digests work again"
            _, lines, _ = quiet(ns["run"], Args(devices), NetBox(), helpers, probe=silent)
            assert not image.exists() and f"{ns['shown'](image)}: the earlier image is removed" in lines


def test_an_address_held_elsewhere_or_an_unknown_ping_is_refused():
    """Review 5565, W3: another inventory entry or NetBox record holding the address refuses; so does a ping that
    ends with an error (only exit 1 is silence)."""
    dup = copy.deepcopy(INVENTORY)
    dup["devices"][2]["ports"] = [{"name": "eno1", "address": "192.0.2.17/24"}]
    assert "is held elsewhere (syn-node-02 port eno1)" in refusal(Args(["syn-node-01"]), inventory=dup)
    dup = copy.deepcopy(INVENTORY)
    dup["addresses"].append({"address": "192.0.2.17/24", "status": "active", "description": "synthetic"})
    assert "the address entry 192.0.2.17/24 (active)" in refusal(Args(["syn-node-01"]), inventory=dup)
    other = {"id": 71, "address": "192.0.2.17/24", "status": {"value": "active"},
             "assigned_object_type": "dcim.interface", "assigned_object": {"name": "eno1", "device": {"name": "syn-x"}}}
    assert "NetBox IP record 71 (active, assigned to syn-x)" in refusal(Args(["syn-node-01"]), api=NetBox(ips=[other]))
    loose = {"id": 72, "address": "192.0.2.17/32", "status": {"value": "active"}, "assigned_object": None}
    assert "NetBox IP record 72 (active, not assigned)" in refusal(Args(["syn-node-01"]), api=NetBox(ips=[loose]))
    own = [{"id": 73, "address": "192.0.2.17/24", "status": {"value": "reserved"}, "assigned_object": None},
           {"id": 74, "address": "192.0.2.12/24", "status": {"value": "active"}, "assigned_object_type": "dcim.interface",
            "assigned_object": {"name": "vmbr0", "device": {"name": "syn-rack"}}}]
    with world() as (tmp, calls, helpers):
        quiet(ns["run"], Args(["syn-node-01", "syn-rack"]), NetBox(ips=own), helpers, probe=silent)
    done = lambda code: type("Done", (), {"returncode": code})()  # noqa: E731
    closed = lambda *a, **k: (_ for _ in ()).throw(OSError("refused"))  # noqa: E731
    assert ns["answering"]("192.0.2.17", run=lambda *a, **k: done(1), connect=closed) == []
    assert ns["answering"]("192.0.2.17", run=lambda *a, **k: done(0), connect=closed) == ["ping"]
    try:
        ns["answering"]("192.0.2.17", run=lambda *a, **k: done(2), connect=closed)
        raise AssertionError("not refused")
    except Refused as error:
        assert "ping ended with exit 2" in str(error)


def test_a_changed_digest_or_a_short_disk_makes_nothing():
    wrong = refusal(Args(["syn-rack"], authorized=["syn-rack=" + "0" * 64]), run_command=secret_runner([]))
    assert "its bundle was not made" in wrong or "no authorization waits" in wrong
    with world() as (tmp, calls, helpers):
        _, _, printed = quiet(ns["run"], Args(["syn-rack"]), NetBox(), helpers, probe=silent)
        saved = ns["shutil"].disk_usage
        ns["shutil"].disk_usage = lambda path: type("U", (), {"free": 1 << 20})()
        runs = []
        try:
            quiet(ns["run"], Args(["syn-rack"], authorized=[f"syn-rack={digests(printed)[0]}"]), NetBox(), helpers,
                  run_command=secret_runner(runs), probe=silent)
            raise AssertionError("not refused")
        except Refused as error:
            assert "MiB free" in str(error) and not runs
        finally:
            ns["shutil"].disk_usage = saved


def test_the_repository_declares_what_the_named_hosts_need():
    """The real inventory and settings: pve-rack's primary port and pve-k3s-01's reserved address, their profiles
    (both one disk, ext4), the site's network; the NetBox record is a stand-in."""
    inventory = ns["load"](ROOT / "services/netbox/inventory.yaml")
    settings = ns["bootstrap"].load_settings(ROOT / "services/proxmox-install/settings.yaml")
    api = NetBox()
    locale = {"country": "xx", "timezone": "Etc/Synthetic", "keyboard": "xx"}
    rack = ns["intent_for"]("pve-rack", inventory, settings, ns["netbox_record"](api, "pve-rack", {}), locale, [KEY])
    node = ns["intent_for"]("pve-k3s-01", inventory, settings, ns["netbox_record"](api, "pve-k3s-01", {}), locale,
                            [KEY])
    assert rack["network"]["address"].endswith(".12/24") and node["network"]["address"].endswith(".17/24")
    assert rack["network"]["gateway"] == node["network"]["gateway"]
    assert (rack["profile"], node["profile"]) == ("rack-utility", "cluster-member")
    assert all(settings["deployment_profiles"][p]["disks"] == 1 for p in (rack["profile"], node["profile"]))
    assert node["target"]["intended_cluster"] == "doku-lab" and rack["target"]["kind"] == "repurposed"
    assert len(ns["trusted_keys"]()) == 2


def main():
    tests = [(name, fn) for name, fn in globals().items() if name.startswith("test_") and callable(fn)]
    for name, fn in tests:
        fn()
    print(f"proxmox-install-onsite: PASS: {len(tests)} checks of the on-site stick's wrapper (synthetic inventory, "
          "fake NetBox and network, the package's onsite-bundle stage run for real)")


if __name__ == "__main__":
    sys.exit(main())
