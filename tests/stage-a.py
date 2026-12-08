"""Offline Stage A baseline, inventory shape and fail-closed command guards."""
from pathlib import Path
import json
import re
import os
import subprocess
import tempfile

import yaml
from jinja2 import StrictUndefined, Template

ROOT = Path(__file__).resolve().parents[1]


def main():
    # The baseline is doku.infra.headless_baseline (make collections); the play names the host stage_a_hostname.
    role_dir = ROOT / "ansible/collections/ansible_collections/doku/infra/roles/headless_baseline"
    assert role_dir.is_dir(), "run `make collections` first"
    defaults = yaml.safe_load((role_dir / "defaults/main.yml").read_text())
    assert defaults["headless_baseline_apt_cache_valid_time"] == 0, "apt metadata refreshed on every run"
    assert set(defaults["headless_baseline_packages"]) == {
        "ca-certificates", "curl", "python3", "qemu-guest-agent", "systemd-timesyncd"
    }
    play = yaml.safe_load((ROOT / "ansible/playbooks/configure-k3s-lab.yml").read_text())[0]
    assert play["hosts"] == "k3s_lab" and play["roles"] == ["doku.infra.headless_baseline"]
    role = yaml.safe_load((role_dir / "tasks/main.yml").read_text())
    hostname = [t["ansible.builtin.hostname"]["name"] for t in role if "ansible.builtin.hostname" in t]
    assert hostname == ["{{ headless_baseline_hostname }}"]
    mapped = Template(play["vars"]["headless_baseline_hostname"], undefined=StrictUndefined)
    assert mapped.render(stage_a_hostname="lab-server-1", inventory_hostname="other") == "lab-server-1"
    assert play["serial"] == 1 and play["become"] is True
    assert "stage_a_configure_approved" in str(play["pre_tasks"])
    start = yaml.safe_load((ROOT / "ansible/playbooks/start-k3s-lab.yml").read_text())[0]
    assert start["hosts"] == "k3s_lab" and start["serial"] == 1
    assert start["vars"]["ansible_host_key_checking"] is True
    assert "groups.get('proxmox', [])" in str(start["tasks"][0])
    assert "hostvars[proxmox_node].ansible_host is defined" in str(start["tasks"][0])
    for task in start["tasks"]:
        if "ansible.builtin.command" in task:
            assert task["delegate_to"] == "{{ proxmox_node }}"
            assert "ansible_host" not in task.get("vars", {})
    commands = [t["ansible.builtin.command"]["argv"] for t in start["tasks"] if "ansible.builtin.command" in t]
    assert [c[:2] for c in commands] == [["qm", "config"], ["qm", "status"], ["qm", "start"]]
    assert all(c[2] == "{{ stage_a_vm_id | string }}" for c in commands)
    assert "stage_a_start_approved" in str(start["tasks"][0])
    assert "stage_a_hostname" in str(start["tasks"][2])
    module = (ROOT / "terraform/modules/headless-vm/main.tf").read_text()
    for forbidden in ("hostpci", "usb", "hook_script", "workstation", "local-exec", "remote-exec"):
        assert forbidden not in module, forbidden
    assert "prevent_destroy = true" in module
    assert re.search(r"ignore_changes\s*=\s*\[started\b", module), "a VM the operator stopped is not started again by an apply"
    make = (ROOT / "Makefile").read_text()
    plan = make.split("stage-a-plan:\n", 1)[1].split("\nstage-a-apply:", 1)[0]
    assert plan.index("rm -f") < plan.index("$(STAGE_A_INPUTS) check") < plan.index(" init ") < plan.index("$(STAGE_A_INPUTS) plan")
    assert "|| { rm -f" in plan
    assert "STAGE_A_PLAN_SHA256" in make and "shasum -a 256 -c" in make
    assert 'output -json ansible_inventory > "$$inventory"' in make
    for target in ("stage-a-start", "stage-a-configure"):
        recipe = make.split(f"{target}:\n", 1)[1].split("\n\n", 1)[0]
        assert recipe.count('inventory="$$work/inventory.json"') == 1, target
    assert 'start-k3s-lab.yml -i ansible/inventories/homelab.yml -i "$$inventory"' in make
    with tempfile.TemporaryDirectory(prefix="stage-a-inventory-") as directory:
        inventory = Path(directory) / "inventory.json"
        inventory.write_text(json.dumps({"all": {"children": {"k3s_lab": {"hosts": {
            f"server-{i}": {"ansible_host": f"192.0.2.{10+i}", "ansible_user": "debian",
                             "stage_a_hostname": f"lab-server-{i}", "stage_a_vm_id": 900+i,
                             "proxmox_node": "pve-lab"}
            for i in range(1, 4)
        }}}}}))
        env = {"PATH": os.environ["PATH"], "HOME": directory, "ANSIBLE_LOCAL_TEMP": directory}
        parsed = json.loads(subprocess.check_output(
            [str(ROOT / ".venv/bin/ansible-inventory"), "-i", "ansible/inventories/homelab.yml", "-i", str(inventory), "--list"],
            cwd=ROOT, env=env, text=True
        ))
        assert parsed["k3s_lab"]["hosts"] == ["server-1", "server-2", "server-3"]
        assert parsed["_meta"]["hostvars"]["server-2"]["stage_a_vm_id"] == 902
        assert parsed["_meta"]["hostvars"]["server-2"]["ansible_host"] == "192.0.2.12"
        node = parsed["_meta"]["hostvars"]["server-2"]["proxmox_node"]
        # The legacy `proxmox` group lists no host (TASK-132): its pve-lab at 192.168.0.14 is pve-compute now, so
        # start-k3s-lab.yml's assertion (proxmox_node in groups['proxmox']) refuses before any delegation.
        assert node not in parsed.get("proxmox", {}).get("hosts", [])
        assert "192.168.0.14" not in json.dumps(parsed["_meta"]["hostvars"])
    with tempfile.TemporaryDirectory(prefix="stage-a-guards-") as home:
        # Drop all runtime credentials and Make overrides; denial happens before any command.
        env = {"PATH": os.environ["PATH"], "HOME": home}
        for target in ("plan", "apply", "start", "configure"):
            command = ["make", "INFISICAL_PROJECT_ID=offline", f"stage-a-{target}"]
            result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
            assert result.returncode != 0, target
            assert "Error 1" in result.stderr, result.stderr
            dry = subprocess.check_output(["make", "-n", *command[1:]], cwd=ROOT, env=env, text=True)
            assert "terraform destroy" not in dry and "workstations-" not in dry
            assert "StrictHostKeyChecking=no" not in dry and "ANSIBLE_HOST_KEY_CHECKING=False" not in dry
    print("PASS: baseline render/packages, generated inventory interface, scoped start, denied live gates and Make dry-runs")


if __name__ == "__main__":
    main()
