#!/usr/bin/env python3
"""Home Assistant OS VM (TASK-040): the root's example, the pinned image, the guards and the places that name
its address agree with each other. Offline."""
import json
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
STACK = ROOT / "terraform/stacks/home-assistant"


def run(*command, stdin=""):
    return subprocess.run(command, input=stdin, capture_output=True, text=True, cwd=ROOT)


def main():
    example = (STACK / "terraform.tfvars.example").read_text()
    makefile = (ROOT / "Makefile").read_text()
    version = re.search(r'^haos_version = "([0-9.]+)"$', example, re.M).group(1)
    assert re.search(rf"^HAOS_VERSION := {re.escape(version)}$", makefile, re.M), "the Makefile's checksum belongs to the example's version"
    assert re.search(r"^HAOS_SHA256 := [0-9a-f]{64}$", makefile, re.M)
    address = re.search(r'ipv4\s*=\s*"(192\.168\.0\.9[1-9])/24"', example).group(1)
    assert 'node    = "pve-management"' in example and "vm_id   = 390" in example

    root = (STACK / "main.tf").read_text()
    assert "initialization" not in root and "prevent_destroy = true" in root, "an appliance with data: no cloud-init, never destroyed by a plan"
    assert "ignore_changes  = [started, disk[0].import_from]" in root, "a newer image version never replaces the running system"
    assert "proxmox_download_file" not in root, "Proxmox cannot unpack .xz: the image comes from scripts/haos-image.sh"

    image = (ROOT / "scripts/haos-image.sh").read_text()
    assert "https://github.com/home-assistant/operating-system/releases/download/$version/haos_ova-$version.qcow2.xz" in image
    assert image.index("sha256sum --check") < image.index("xz --decompress") < image.index('mv "$work/image.qcow2" "$target"'), "verified before it is unpacked and published"
    assert not re.search(r"\|\s*(ba)?sh\b", image), "nothing downloaded is run"
    for arguments in (("192.168.0.13", version, "a" * 64), ("192.168.0.10", "18.5.rc1", "a" * 64), ("192.168.0.10", version, "abc")):
        assert run("scripts/haos-image.sh", *arguments).returncode == 2, arguments

    wanted = {"node": "pve-management", "vm_id": 390, "ipv4": f"{address}/24", "gateway": "192.168.0.1", "dns": ["192.168.0.20", "9.9.9.9"]}
    for change in ({"node": "pve-old"}, {"vm_id": 100}, {"ipv4": "192.168.0.20/24"}, {"gateway": "10.0.0.1"}, {"dns": ["$(id)"]}):
        assert run("scripts/haos-network.sh", "apply", stdin=json.dumps(wanted | change)).returncode == 2, change
    assert run("scripts/haos-network.sh", "delete", stdin=json.dumps(wanted)).returncode == 2

    for target, gate in (("home-assistant-image", "HOME_ASSISTANT_IMAGE_APPROVED"), ("home-assistant-apply", "HOME_ASSISTANT_APPLY_APPROVED"),
                         ("home-assistant-network", "HOME_ASSISTANT_NETWORK_APPROVED"), ("home-assistant-plan", "HOME_ASSISTANT_ALLOCATION_REVIEWED")):
        refused = run("make", target)
        assert refused.returncode != 0 and gate in refused.stderr, target

    rewrites = {r["domain"]: r["answer"] for r in yaml.safe_load((ROOT / "ansible/vars/dns.yml").read_text())["adguard_rewrites"]}
    assert rewrites["homeassistant.home.arpa"] == address, "a name straight to the VM: it works without the cluster"
    assert rewrites["homeassistant.doku-lab.net"] == "192.168.0.21", "the usual name, through the edge pair (ADR-020), not the cluster"
    edge = {s["name"]: s for s in yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())["edge_sites"]}
    assert edge["homeassistant"]["backend"] == f"http://{address}:80" and edge["homeassistant"].get("lan_only") is True
    sources = json.loads((ROOT / "services/homepage/metrics/sources.json").read_text())
    assert any(s.get("url") == f"http://{address}/manifest.json" for s in sources["services"].values())
    assert f'address = "http://{address}/manifest.json"' in (ROOT / "services/observability/infrastructure.alloy").read_text()
    inventory = yaml.safe_load((ROOT / "services/netbox/inventory.yaml").read_text())
    assert {"root": "home-assistant", "group": "home_assistant", "role": "home-assistant", "platform": "home-assistant-os"} in inventory["iac_roots"]
    assert any(r.get("role") == "home-assistant" and r["start"] == "192.168.0.91" and r["end"] == "192.168.0.99" for r in inventory["ranges"])
    print("home-assistant: ok")


if __name__ == "__main__":
    main()
