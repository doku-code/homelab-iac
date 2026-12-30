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
    assert 'node    = "pve-core"' in example and "vm_id   = 390" in example and 'disk_datastore = "core-vms"' in example

    root = (STACK / "main.tf").read_text()
    assert "initialization" not in root and "prevent_destroy = true" in root, "an appliance with data: no cloud-init, never destroyed by a plan"
    assert "ignore_changes  = [started, disk[0].import_from]" in root, "a newer image version never replaces the running system"
    assert "proxmox_download_file" not in root, "Proxmox cannot unpack .xz: the image comes from scripts/haos-image.sh"

    image = (ROOT / "scripts/haos-image.sh").read_text()
    assert "https://github.com/home-assistant/operating-system/releases/download/$version/haos_ova-$version.qcow2.xz" in image
    assert image.index("sha256sum --check") < image.index("xz --decompress") < image.index('mv "$work/image.qcow2" "$target"'), "verified before it is unpacked and published"
    assert not re.search(r"\|\s*(ba)?sh\b", image), "nothing downloaded is run"
    assert 'pvesm status --storage "$storage"' in image and "no fallback to node-local storage" in image, "media must be active on the node"
    assert "awk -v s=\"$storage\" '$1 == s {print $3}' || true)" in image, "a missing storage still reaches the refusal under set -e"
    assert '*\'"shared":1\'*' in image and "has no import content type" in image, "shared and the import content are checked"
    assert "-name '.haos.??????' -mmin +1440" in image, "leftover work directories older than a day are cleaned"
    assert image.index("flock --wait") < image.index('if [ -s "$target" ]') < image.index("curl "), "the lock is taken before the image is looked for or fetched"
    for arguments in (("192.168.0.13", version, "a" * 64), ("192.168.0.10", "18.5.rc1", "a" * 64), ("192.168.0.10", version, "abc"),
                      ("192.168.0.10", version, "a" * 64, "local"), ("192.168.0.10", version, "a" * 64, "$(id)")):
        assert run("scripts/haos-image.sh", *arguments).returncode == 2, arguments

    wanted = {"node": "pve-core", "vm_id": 390, "ipv4": f"{address}/24", "gateway": "192.168.0.1", "dns": ["192.168.0.20", "9.9.9.9"]}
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
    packages()
    print("home-assistant: ok")


def packages():
    """The lighting package: valid, manual control wins, nobody named, and the deploy script keeps its guards."""
    files = sorted((ROOT / "services/home-assistant/packages").glob("*.yaml"))
    assert files, "at least one package"
    entities = set()
    for path in files:
        text = path.read_text()
        assert not re.search(r"\b(person|device_tracker)\.", text), f"{path.name}: presence is zone.home, no person or phone in Git"
        assert "!secret" not in text, f"{path.name}: packages carry no secrets"
        data = yaml.safe_load(text)
        for automation in data.get("automation", []):
            assert re.fullmatch(r"[a-z_]+", automation["id"]) and automation["alias"] and automation["description"], automation.get("id")
            assert automation.get("mode") in ("single", "restart", "queued", "parallel"), automation["id"]
            turns_on = "light.turn_on" in json.dumps(automation["actions"])
            assert not turns_on or automation.get("conditions") or "choose" in json.dumps(automation["actions"]), \
                f"{automation['id']}: an automation that turns lights on has conditions"
        for name, script in data.get("script", {}).items():
            assert re.fullmatch(r"[a-z_]+", name) and script["alias"] and script.get("mode") == "restart", name
        entities |= set(re.findall(r"\b((?:light|media_player|input_boolean|scene|script)\.[a-z0-9_]+)\b", text))
    lighting = yaml.safe_load((ROOT / "services/home-assistant/packages/lighting.yaml").read_text())
    welcome = next(a for a in lighting["automation"] if a["id"] == "lighting_welcome_home")
    assert {"condition": "state", "entity_id": "light.entrance", "state": "off"} in welcome["conditions"], "never overrides a light already on"
    evening = next(a for a in lighting["automation"] if a["id"] == "lighting_evening")
    assert "'is_state', 'on'" in json.dumps(evening["actions"]), "sunset only changes lights that are on"
    assert entities <= {"light.entrance", "media_player.living_room_apple_tv", "input_boolean.lighting_movie_mode",
                        "scene.lighting_before_movie", "script.movie_time", "light.turn_on", "light.turn_off",
                        "script.reload", "input_boolean.turn_on", "input_boolean.turn_off", "scene.create",
                        "scene.turn_on"}, entities

    script = (ROOT / "scripts/home-assistant-config.py").read_text()
    assert 'NODE, VMID, URL = "192.168.0.11", "390", "http://192.168.0.91"' in script, "pve-core, the VM's node since 2026-12-30 (#1101)"
    assert script.index('guest("ha", "core", "check")') < script.index('guest("ha", "core", "restart")'), "checked before any restart"
    assert "if not restart_approved" in script and "HOME_ASSISTANT_TOKEN" in script and "print(token" not in script
    makefile = (ROOT / "Makefile").read_text()
    assert 'test "$(HOME_ASSISTANT_CONFIG_APPROVED)" = yes' in makefile


if __name__ == "__main__":
    main()
