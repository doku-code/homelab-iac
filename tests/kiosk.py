#!/usr/bin/env python3
"""The rack display's kiosk VM (#465), offline: what is declared and what is gated.

- The root (terraform/stacks/kiosk): the profile of directive AE on the shared module, the allocation left to the lead
  (no default VMID or address), the hardware variables null or empty by default and refused until the module can
  express them, no host-specific identifier in the root, start on boot off. The plans themselves are the root's tofu
  test (make kiosk-check).
- The resource mappings and the host play: approval-gated Make targets, never reached by a default target, a test or
  the validation workflow; the role refuses without approval (check mode aside), touches no boot configuration and has
  its inverse.
- The hand-over hookscript, run against a fake sysfs: nothing without the display mapping; with it, the console and
  the two functions are taken and recorded, and given back at post-stop; a missing device refuses the start and
  gives back what was taken.
- The VFCT reader on a synthetic table: the right image, unchanged on a second run, refusals.
- No HA resource for the kiosk anywhere in the repository.
Nothing here reaches a host, the cluster or a network.
"""
import os
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
STACK = ROOT / "terraform/stacks/kiosk"
ROLE = ROOT / "ansible/roles/pve_kiosk_display"
PLAYBOOK = ROOT / "ansible/playbooks/configure-kiosk-display-host.yml"
HOOK = ROLE / "files/kiosk-display.sh"
VFCT = ROLE / "files/kiosk-vfct-rom.py"
MAKEFILE = (ROOT / "Makefile").read_text()


def variable(text, name):
    match = re.search(rf'^variable "{name}" \{{\n(.*?)^\}}', text, re.M | re.S)
    assert match, name
    return match.group(1)


def target(name):
    match = re.search(rf"^{re.escape(name)}:\n((?:\t.*\n)*)", MAKEFILE, re.M)
    assert match, name
    return match.group(1)


def test_root():
    main = (STACK / "main.tf").read_text()
    variables = (STACK / "variables.tf").read_text()
    # The shared guest module, pinned by commit with its tag beside it; no VM resource of the root's own.
    assert re.search(r'source = "git::https://git\.doku-lab\.net/doku-automation/doku-tofu-modules\.git//modules/headless-vm\?ref=[0-9a-f]{40}" # v1\.4\.0', main)
    code = "\n".join(line.split("#")[0] for line in main.splitlines())
    assert "proxmox_virtual_environment_vm" not in code and not re.search(r"\b(hostpci|usb|efi_disk|vga)\s*\{", code)
    # Directive AE's profile, start on boot off, the guest agent and serial console of the module.
    for name, value in (("node", '"pve-lab"'), ("name", '"infra-kiosk-01"'), ("cores", "2"), ("memory_mib", "2048"), ("disk_gb", "16"),
                        ("on_boot", "false"), ("disk_datastore", '"local-lvm"')):
        assert re.search(rf"default\s+= {re.escape(value)}\n", variable(variables, name)), name
    assert "started       = true" in main and "on_boot       = var.on_boot" in main and "serial_device = true" in main
    # The allocation is the lead's: no default, bounded to the free part of the infrastructure range, one slot.
    for name in ("vm_id", "ipv4"):
        assert not re.search(r"^\s*default\s*=", variable(variables, name), re.M), f"{name}: no invented allocation"
    assert "contains([356, 357, 358, 359], var.vm_id)" in variable(variables, "vm_id")
    assert 'var.ipv4 == "192.168.0.${var.vm_id - 300}/24"' in variable(variables, "ipv4")
    example = (STACK / "terraform.tfvars.example").read_text()
    assert "vm_id            = 356" in example and 'ipv4             = "192.168.0.56/24"' in example, "the proposal is visible"
    # The hardware: null, empty and seabios by default; only mapping names, never a host's address; refused until the
    # module carries the inputs.
    assert re.search(r"default\s+= null\n", variable(variables, "display_mapping"))
    assert re.search(r"default\s+= \[\]\n", variable(variables, "touch_mappings"))
    assert re.search(r'default\s+= "seabios"\n', variable(variables, "firmware"))
    assert 'var.display_mapping == "kiosk-display"' in variable(variables, "display_mapping")
    assert 'contains(["kiosk-touch", "kiosk-hid"], m)' in variable(variables, "touch_mappings")
    assert "precondition" in main and "condition     = !local.hardware_requested" in main
    for path in STACK.rglob("*"):
        if path.is_file() and path.suffix in (".tf", ".example"):
            text = path.read_text()
            assert not re.search(r"\b0000:[0-9a-f]{2}:[0-9a-f]{2}", text), f"{path}: a host PCI address"
            assert not re.search(r"\b(1002:1681|27c0:0859|1b1c:1d0d)\b", text), f"{path}: a host device id"
    tests = (STACK / "tests/kiosk.tftest.hcl").read_text()
    for run in ("infra_kiosk_01_on_pve_lab", "the_display_waits_for_the_module", "the_touch_devices_wait_for_the_module",
                "uefi_waits_for_the_module", "a_host_address_is_not_a_mapping"):
        assert f'run "{run}"' in tests, run
    assert "length(module.guest.vm.hostpci) == 0" in tests and "length(module.guest.vm.usb) == 0" in tests
    print("PASS: the kiosk root: directive AE's profile on headless-vm v1.4.0, allocation left to the lead (proposal 356/.56), "
          "start on boot off, no host identifier with the defaults, the second stage refused until the module has its inputs")


def test_gates():
    env = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"}
    for name, variable_name in (("kiosk-mappings", "KIOSK_MAPPINGS_APPROVED"), ("kiosk-mappings-remove", "KIOSK_MAPPINGS_APPROVED"),
                                ("kiosk-display-host", "KIOSK_DISPLAY_HOST_APPROVED"), ("kiosk-apply", "KIOSK_APPLY_APPROVED"),
                                ("kiosk-plan", "KIOSK_ALLOCATION_REVIEWED")):
        recipe = target(name)
        assert recipe.lstrip("\t").startswith(f'@test "$({variable_name})" = yes'), f"{name}: the approval is its first step"
        result = subprocess.run(["make", "--no-print-directory", name], cwd=ROOT, env=env, capture_output=True, text=True)
        assert result.returncode != 0 and variable_name in result.stderr, (name, result.stderr)
    # Only these targets name the host play; the validation workflow only runs the offline check.
    users = [line for line in MAKEFILE.splitlines() if "configure-kiosk-display-host.yml" in line and not line.startswith("#")]
    assert len(users) == 2 and "--syntax-check" in users[0] and "--syntax-check" in target("kiosk-check"), users
    assert users[1] in target("kiosk-display-host") and "-e kiosk_display_host_approved=true" in target("kiosk-display-host")
    workflows = "".join(p.read_text() for p in (ROOT / ".forgejo/workflows").glob("*.yml"))
    assert "make kiosk-check" in workflows
    assert not re.search(r"kiosk-(display-host|mappings|plan|apply)\b", workflows), "no workflow reaches the cluster"
    default_goal = re.search(r"^\.DEFAULT_GOAL\s*:?=\s*(\S+)", MAKEFILE, re.M)
    first = default_goal.group(1) if default_goal else re.search(r"^([a-z][\w-]*):", MAKEFILE, re.M).group(1)
    assert not first.startswith("kiosk"), first
    # The mappings: the whole adapter by its slot (every function), the two USB devices by vendor and product, the
    # IOMMU check, the token's permission; the inverse refuses while a VM uses one.
    mappings = target("kiosk-mappings")
    assert "KIOSK_GPU_DEVICE ?= 0000:64:00\n" in MAKEFILE and "KIOSK_TOUCH_ID ?= 27c0:0859\n" in MAKEFILE and "KIOSK_HID_ID ?= 1b1c:1d0d\n" in MAKEFILE
    assert "--id kiosk-display" in mappings and "/cluster/mapping/usb --id $$1" in mappings and "shares its IOMMU group" in mappings
    assert mappings.count("PVEMappingUser") == 2 and 'test "$$(hostname)" = pve-lab' in mappings
    assert "still uses a kiosk mapping" in target("kiosk-mappings-remove")
    assert "igpu" not in mappings and "MGMT_GPU" not in mappings, "pve-management's mapping is not touched"

    # The role: pve-lab only, approval or check mode, both states; no boot-time change anywhere in it.
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    gate = tasks[0]["ansible.builtin.assert"]["that"]
    assert "ansible_facts['hostname'] == 'pve-lab'" in gate and "ansible_check_mode or (kiosk_display_host_approved | bool)" in gate
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["kiosk_display_host_approved"] is False and defaults["kiosk_display_state"] == "present"
    assert {t["name"] for t in tasks} >= {"Present", "Absent"}
    role_text = "\n".join(line for p in ROLE.rglob("*") if p.is_file() for line in p.read_text().splitlines()
                          if not line.lstrip().startswith("#"))
    for forbidden in ("/etc/default/grub", "update-grub", "update-initramfs", "/etc/modprobe.d", "/etc/modules", "vfio-pci.ids",
                      "blacklist", "reboot", "proxmox-boot-tool", "/etc/kernel/cmdline"):
        assert not re.search(rf"(?<![\w-]){re.escape(forbidden)}(?![\w-])", role_text), f"the selected approach changes nothing at boot: {forbidden}"
    play = yaml.safe_load(PLAYBOOK.read_text())
    assert [p["hosts"] for p in play] == ["pve-lab"] and play[0]["roles"] == ["pve_kiosk_display"]
    absent = next(t for t in tasks if t["name"] == "Absent")["block"]
    assert any("Refuse while a VM names it" in t["name"] for t in absent), "the inverse refuses while the hook is in use"
    print("PASS: the mappings and the host play run only through their approval-gated targets (refused without it), no "
          "workflow or default target reaches them; the role is pve-lab only, changes nothing at boot and has its inverse")


def fake_sysfs(top):
    sysfs = top / "sys"
    for driver in ("amdgpu", "snd_hda_intel", "vfio-pci"):
        (sysfs / "bus/pci/drivers" / driver).mkdir(parents=True)
        for name in ("bind", "unbind"):
            (sysfs / "bus/pci/drivers" / driver / name).write_text("")
    for dev, driver in (("0000:64:00.0", "amdgpu"), ("0000:64:00.1", "snd_hda_intel")):
        path = sysfs / "bus/pci/devices" / dev
        path.mkdir(parents=True)
        (path / "driver").symlink_to(sysfs / "bus/pci/drivers" / driver)
    for n, name in ((0, "(S) dummy device"), (1, "(M) frame buffer device")):
        console = sysfs / f"class/vtconsole/vtcon{n}"
        console.mkdir(parents=True)
        (console / "name").write_text(name + "\n")
        (console / "bind").write_text("1")
    return sysfs


def run_hook(top, phase, config, devices=("0000:64:00.0", "0000:64:00.1")):
    conf = top / "conf"
    conf.mkdir(exist_ok=True)
    (conf / "devices").write_text("# test\n" + "".join(f"{d}\n" for d in devices))
    qm = top / "qm"
    qm.write_text(f"#!/bin/sh\ncat <<'END'\n{config}\nEND\n")
    qm.chmod(0o755)
    env = dict(os.environ, KIOSK_SYSFS=str(top / "sys"), KIOSK_CONF=str(conf), KIOSK_RUN=str(top / "run"),
               KIOSK_LOG=str(top / "hook.log"), KIOSK_QM=str(qm))
    return subprocess.run(["bash", str(HOOK), "356", phase], env=env, capture_output=True, text=True)


def test_hook():
    with tempfile.TemporaryDirectory() as directory:
        top = Path(directory)
        sysfs = fake_sysfs(top)
        drivers = sysfs / "bus/pci/drivers"
        # Without the mapping (the first stage), or with another mapping of a similar name: nothing is touched.
        plain = "boot: order=scsi0\nhookscript: local:snippets/kiosk-display.sh\nvga: std"
        for config in (plain, plain + "\nhostpci0: mapping=kiosk-display-2,pcie=1"):
            assert run_hook(top, "pre-start", config).returncode == 0
            assert not (top / "run").exists() and (sysfs / "class/vtconsole/vtcon1/bind").read_text() == "1"
            assert (drivers / "amdgpu/unbind").read_text() == ""
        # With the mapping: the framebuffer console is detached (the dummy one is not), both functions are unbound from
        # their host drivers and recorded.
        mapped = plain + "\nhostpci0: mapping=kiosk-display,pcie=1,romfile=kiosk-680m-vbios.rom"
        result = run_hook(top, "pre-start", mapped)
        assert result.returncode == 0, result
        assert (sysfs / "class/vtconsole/vtcon1/bind").read_text().strip() == "0"
        assert (sysfs / "class/vtconsole/vtcon0/bind").read_text() == "1"
        assert (drivers / "amdgpu/unbind").read_text().strip() == "0000:64:00.0"
        assert (drivers / "snd_hda_intel/unbind").read_text().strip() == "0000:64:00.1"
        assert (top / "run/drivers").read_text() == "0000:64:00.0 amdgpu\n0000:64:00.1 snd_hda_intel\n"
        # post-stop gives back to the recorded drivers and reattaches the console; a second post-stop does nothing.
        assert run_hook(top, "post-stop", mapped).returncode == 0
        assert (drivers / "amdgpu/bind").read_text().strip() == "0000:64:00.0"
        assert (drivers / "snd_hda_intel/bind").read_text().strip() == "0000:64:00.1"
        assert (sysfs / "class/vtconsole/vtcon1/bind").read_text().strip() == "1"
        assert not (top / "run/drivers").exists() and not (top / "run/consoles").exists()
        log = (top / "hook.log").read_text()
        assert "unbound from amdgpu" in log and "given back to amdgpu" in log
        assert run_hook(top, "post-stop", mapped).returncode == 0
    with tempfile.TemporaryDirectory() as directory:
        top = Path(directory)
        sysfs = fake_sysfs(top)
        # A device that is not on this host: the start is refused and what was taken is given back.
        mapped = "hostpci0: mapping=kiosk-display,pcie=1"
        result = run_hook(top, "pre-start", mapped, devices=("0000:64:00.0", "0000:99:00.0"))
        assert result.returncode == 1
        assert (sysfs / "bus/pci/drivers/amdgpu/bind").read_text().strip() == "0000:64:00.0", "given back"
        assert (sysfs / "class/vtconsole/vtcon1/bind").read_text().strip() == "1", "console reattached"
        assert "0000:99:00.0 is not on this host" in (top / "hook.log").read_text()
        # Every other phase does nothing.
        for phase in ("post-start", "pre-stop"):
            assert run_hook(top, phase, mapped).returncode == 0
    print("PASS: the hookscript (fake sysfs): nothing without the mapping; with it the framebuffer console and both functions "
          "are taken and recorded, given back at post-stop; a device missing from the host refuses the start and gives back")


def vfct_table(images):
    body = b""
    offset = 36 + 16 + 4 + 4 + 16
    for (vendor, device), data in images:
        body += struct.pack("<IIIHHHHII", 0x64, 0, 0, vendor, device, 0x1002, 0x0123, 1, len(data)) + data
    header = b"VFCT" + struct.pack("<I", offset + len(body)) + b"\x01" + b"\x00" * 27
    return header + b"\x00" * 16 + struct.pack("<II", offset, 0) + b"\x00" * 16 + body


def test_vfct():
    rom = b"\x55\xaa" + b"\x01" * 510
    other = b"\x55\xaa" + b"\x02" * 254
    with tempfile.TemporaryDirectory() as directory:
        top = Path(directory)
        table = top / "VFCT"
        table.write_bytes(vfct_table([((0x1002, 0x7340), other), ((0x1002, 0x1681), rom)]))
        out = top / "kvm/kiosk.rom"
        out.parent.mkdir()

        def run(*argv):
            return subprocess.run([sys.executable, str(VFCT), "--table", str(table), "--out", str(out), *argv], capture_output=True, text=True)

        first = run("--device", "1002:1681")
        assert first.returncode == 0 and first.stdout.strip() == "written 512", first
        assert out.read_bytes() == rom and (out.stat().st_mode & 0o777) == 0o644
        assert run("--device", "1002:1681").stdout.strip() == "unchanged"
        assert run("--device", "1002:9999").returncode == 1
        table.write_bytes(vfct_table([((0x1002, 0x1681), b"\x00\x00" + rom[2:])]))
        refused = run("--device", "1002:1681")
        assert refused.returncode == 1 and "55 AA" in refused.stderr and out.read_bytes() == rom, "a bad image never replaces the file"
        table.write_bytes(b"XXXX" + b"\x00" * 100)
        assert run("--device", "1002:1681").returncode == 1
    print("PASS: the VFCT reader writes the adapter's image (by vendor:device, 55 AA), leaves it unchanged on a second run "
          "and refuses a missing device, a non-ROM image or another table")


def test_no_ha_and_documents():
    # No HA resource for the kiosk: the cluster's HA would restart it on a node where no display is plugged in.
    for path in list((ROOT / "terraform").rglob("*.tf")) + list((ROOT / "ansible").rglob("*.yml")) + [ROOT / "Makefile"]:
        text = path.read_text(errors="ignore")
        if "kiosk" in text:
            assert not re.search(r"haresource|ha-manager|/cluster/ha/", text), f"{path}: an HA resource for the kiosk"
    runbook = (ROOT / "docs/guides/kiosk-vm.md").read_text()
    design = (ROOT / "docs/architecture/kiosk-display.md").read_text()
    for heading in ("## Destination host requirements", "## Reassigning the mappings", "## Moving the cable", "## Cold migration",
                    "## Backup and restore", "## When the display hardware is absent", "## Giving the console back to the host",
                    "## No high availability"):
        assert heading in runbook, heading
    for heading in ("## Findings", "## Selected approach", "## Alternatives", "## Known from sources, and what only a trial shows",
                    "## What the shared module lacks", "## Operator decision"):
        assert heading in design, heading
    for workload in ("k3s-server-03", "infra-identity-01", "pg-02", "dns-02"):
        assert workload in design, workload
    print("PASS: no HA resource names the kiosk; the runbook and the design carry their required sections")


def main():
    test_root()
    test_gates()
    test_hook()
    test_vfct()
    test_no_ha_and_documents()


if __name__ == "__main__":
    main()
