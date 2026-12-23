#!/usr/bin/env python3
"""The rack display's kiosk VM (#465), offline: what is declared and what is gated.

- The root (terraform/stacks/kiosk): the profile of directive AE on the shared module (v1.5.0), the allocation left to
  the lead (no default VMID or address), the hardware variables null or empty by default and passed to the module's
  passthrough inputs, no host-specific identifier in the root, start on boot off. The plans themselves are the root's tofu
  test (make kiosk-check).
- The resource mappings and the host play: approval-gated Make targets, never reached by a default target, a test or
  the validation workflow; the role refuses without approval (check mode aside), touches no boot configuration and has
  its inverse.
- The hand-over hookscript, run against a fake sysfs whose driver links move as Proxmox moves them: nothing without
  the display mapping; with it, the console and the two functions (audio first) are taken and added to a record that
  is never truncated; post-stop leaves them on vfio-pci unless the rebind is switched on, then gives back in reverse;
  a missing device or a failing unbind refuses the start and gives back what that run took.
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
    # The shared guest module, pinned by commit with its tag beside it (v1.5.0 or later: the passthrough inputs; the
    # release itself is checked in tests/collection-adoption.py); no VM resource of the root's own.
    pin = re.search(r'source = "git::https://git\.doku-lab\.net/doku-automation/doku-tofu-modules\.git//modules/headless-vm\?ref=[0-9a-f]{40}" # v(\d+)\.(\d+)\.(\d+)\n', main)
    assert pin and tuple(map(int, pin.groups())) >= (1, 5, 0), pin
    code = "\n".join(line.split("#")[0] for line in main.splitlines())
    assert "proxmox_virtual_environment_vm" not in code and not re.search(r"\b(hostpci|usb|efi_disk|vga)\s*\{", code)
    # Directive AE's profile, start on boot off, the guest agent and serial console of the module.
    for name, value in (("node", '"pve-lab"'), ("name", '"infra-kiosk-01"'), ("cores", "2"), ("memory_mib", "2048"), ("disk_gb", "16"),
                        ("on_boot", "false"), ("disk_datastore", '"local-lvm"')):
        assert re.search(rf"default\s+= {re.escape(value)}\n", variable(variables, name)), name
    assert all(re.search(rf"^\s*{k}\s*=\s*{re.escape(v)}", main, re.M) for k, v in
               (("started", "var.started"), ("on_boot", "var.on_boot"), ("serial_device", "true"), ("agent_timeout", '"2m"')))
    assert re.search(r"default\s+= true\n", variable(variables, "started"))
    # The generic image: the genericcloud kernel (linux-image-cloud-amd64) has no amdgpu.
    assert "debian-13-generic-amd64" in variable(variables, "image_id") and "genericcloud" not in variable(variables, "image_id").split("error_message")[0].split("description")[0]
    assert 'debian-13-generic-amd64-20261116-2664.qcow2"' in (STACK / "terraform.tfvars.example").read_text()
    # The allocation is the lead's: no default, bounded to the free part of the infrastructure range, one slot.
    for name in ("vm_id", "ipv4"):
        assert not re.search(r"^\s*default\s*=", variable(variables, name), re.M), f"{name}: no invented allocation"
    assert "contains([356, 357, 358, 359], var.vm_id)" in variable(variables, "vm_id")
    assert 'var.ipv4 == "192.168.0.${var.vm_id - 300}/24"' in variable(variables, "ipv4")
    example = (STACK / "terraform.tfvars.example").read_text()
    assert "vm_id            = 356" in example and 'ipv4             = "192.168.0.56/24"' in example, "the proposal is visible"
    # The hardware: null, empty and seabios by default; only mapping names, never a host's address; passed to the
    # module's v1.5.0 inputs (every one at the module's default while the variables are at theirs).
    assert re.search(r"default\s+= null\n", variable(variables, "display_mapping"))
    assert re.search(r"default\s+= \[\]\n", variable(variables, "touch_mappings"))
    assert re.search(r'default\s+= "seabios"\n', variable(variables, "firmware"))
    assert re.search(r"default\s+= null\n", variable(variables, "hook_script"))
    assert 'var.hook_script == "local:snippets/kiosk-display.sh"' in variable(variables, "hook_script")
    # Two functions, never the slot: function 0 with the ROM, its audio function as the second mapping.
    assert '{ mapping = var.display_mapping, pcie = true, rom_file = "kiosk-680m-vbios.rom" }' in main
    assert '{ mapping = "${var.display_mapping}-audio", pcie = true, rom_file = null }' in main
    # The adapter never without the hook (Proxmox would take it from amdgpu with the console attached).
    hook_check = re.search(r'resource "terraform_data" "display_needs_hook" \{(.*?)\n\}', main, re.S).group(1)
    assert "condition     = var.display_mapping == null || var.hook_script != null" in hook_check
    assert 'var.display_mapping == "kiosk-display"' in variable(variables, "display_mapping")
    assert 'contains(["kiosk-touch", "kiosk-hid"], m)' in variable(variables, "touch_mappings")
    assert "hardware_requested" not in main and "hardware_stage" not in main, "the second stage is no longer refused"
    for line in ("bios                = local.hardware.firmware", "efi_disk            = local.hardware.efi_disk",
                 "vga_type            = local.hardware.vga_type", "hostpci             = local.hardware.hostpci",
                 "usb                 = local.hardware.usb", "hook_script_file_id = local.hardware.hook_script"):
        assert line in main, line
    assert 'efi_disk = var.firmware == "ovmf" ? { datastore_id = var.disk_datastore, pre_enrolled_keys = false } : null' in main
    assert 'vga_type = var.display_mapping == null ? null : "std"' in main, "the virtual display kept beside the adapter"
    assert "xvga" not in code, "the virtual display stays primary: no xvga"
    for path in STACK.rglob("*"):
        if path.is_file() and path.suffix in (".tf", ".example"):
            text = path.read_text()
            assert not re.search(r"\b0000:[0-9a-f]{2}:[0-9a-f]{2}", text), f"{path}: a host PCI address"
            assert not re.search(r"\b(1002:1681|27c0:0859|1b1c:1d0d)\b", text), f"{path}: a host device id"
    tests = (STACK / "tests/kiosk.tftest.hcl").read_text()
    for run in ("infra_kiosk_01_on_pve_lab", "the_passthrough_stage", "the_display_needs_the_hook", "touch_devices_alone",
                "uefi_alone", "a_host_address_is_not_a_mapping", "a_hook_elsewhere_is_refused",
                "the_cloud_kernel_image_is_refused", "the_second_stage_applies_on_a_stopped_vm"):
        assert f'run "{run}"' in tests, run
    for check in ("length(module.guest.vm.hostpci) == 0", "length(module.guest.vm.usb) == 0", "length(module.guest.vm.efi_disk) == 0",
                  "length(module.guest.vm.vga) == 0", 'module.guest.vm.hostpci[1].mapping == "kiosk-display-audio"',
                  'module.guest.vm.hook_script_file_id == "local:snippets/kiosk-display.sh"'):
        assert check in tests, check
    assert "hardware_stage" not in tests
    print("PASS: the kiosk root: directive AE's profile on headless-vm (its v1.5.0 inputs), allocation left to the lead (proposal 356/.56), "
          "start on boot off, no host identifier with the defaults, the second stage through the module's passthrough inputs")


def test_gates():
    env = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"}
    for name, variable_name in (("kiosk-mappings", "KIOSK_MAPPINGS_APPROVED"), ("kiosk-mappings-remove", "KIOSK_MAPPINGS_APPROVED"),
                                ("kiosk-display-host", "KIOSK_DISPLAY_HOST_APPROVED"), ("kiosk-apply", "KIOSK_APPLY_APPROVED"),
                                ("kiosk-plan", "KIOSK_ALLOCATION_REVIEWED"), ("kiosk-root-options", "KIOSK_ROOT_OPTIONS_APPROVED")):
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
    assert not re.search(r"kiosk-(display-host|mappings|plan|apply|root-options)\b", workflows), "no workflow reaches the cluster"
    default_goal = re.search(r"^\.DEFAULT_GOAL\s*:?=\s*(\S+)", MAKEFILE, re.M)
    first = default_goal.group(1) if default_goal else re.search(r"^([a-z][\w-]*):", MAKEFILE, re.M).group(1)
    assert not first.startswith("kiosk"), first
    # The mappings: function 0 and its audio function, each by its full address (a slot would pass the PSP and the USB4
    # controllers too), the two USB devices by vendor and product, the IOMMU check, the token's permission; an existing
    # mapping with another path is refused, never updated; the inverse refuses while a VM uses one and takes the
    # permission off.
    mappings = target("kiosk-mappings")
    assert "KIOSK_GPU_DEVICE ?= 0000:64:00.0\n" in MAKEFILE and "KIOSK_AUDIO_DEVICE ?= 0000:64:00.1\n" in MAKEFILE
    assert "KIOSK_TOUCH_ID ?= 27c0:0859\n" in MAKEFILE and "KIOSK_HID_ID ?= 1b1c:1d0d\n" in MAKEFILE
    assert '"kiosk-display $(KIOSK_GPU_DEVICE) graphics-adapter" "kiosk-display-audio $(KIOSK_AUDIO_DEVICE) HDMI-audio-function"' in mappings
    assert "is not one function (domain:bus:slot.function)" in mappings and "exists with another path" in mappings
    assert "/cluster/mapping/pci --id $$1" in mappings and "/cluster/mapping/usb --id $$1" in mappings and "shares its IOMMU group" in mappings
    assert "pci/kiosk-display pci/kiosk-display-audio usb/kiosk-touch usb/kiosk-hid" in mappings and 'test "$$(hostname)" = pve-lab' in mappings
    # The options only root@pam may set (Proxmox: "only root can set 'hookscript' config", "only root@pam can set
    # 'romfile' option"), written as the root declares them: the VM from the root's own output, refused while it runs
    # and on another host, the values exactly those of main.tf, and the result printed.
    options = target("kiosk-root-options")
    main = (STACK / "main.tf").read_text()
    assert re.search(r'rom_file\s*=\s*"kiosk-680m-vbios\.rom"', main) and "local:snippets/kiosk-display.sh" in (STACK / "variables.tf").read_text()
    assert 'mapping = var.display_mapping, pcie = true' in main and '"${var.display_mapping}-audio", pcie = true' in main
    assert "output -json ansible_inventory" in options and "grep -Eq '^[0-9]+$$'" in options, "the VMID is the root's output, numeric"
    assert 'test \\"\\$$(hostname)\\" = pve-lab' in options and "stop it first" in options and "stopped" in options
    assert "qm set $$vmid --hookscript local:snippets/kiosk-display.sh;" in options
    assert ("qm set $$vmid --hostpci0 mapping=kiosk-display,pcie=1,romfile=kiosk-680m-vbios.rom "
            "--hostpci1 mapping=kiosk-display-audio,pcie=1;") in options
    assert options.rstrip().endswith('qm config $$vmid"') and options.count("qm set") == 2
    assert "--delete" not in options and "qm start" not in options and "qm stop" not in options and "reset" not in options
    assert "kiosk-root-options" in re.search(r"^\.PHONY: kiosk-check.*$", MAKEFILE, re.M).group(0)
    removal = target("kiosk-mappings-remove")
    assert "still uses a kiosk mapping" in removal and "pveum acl delete /mapping/$$p" in removal and "kiosk-(display|display-audio|touch|hid)" in removal
    assert "igpu" not in mappings and "MGMT_GPU" not in mappings, "pve-management's mapping is not touched"

    # The role: pve-lab only, approval or check mode, both states; no boot-time change anywhere in it.
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    gate = tasks[0]["ansible.builtin.assert"]["that"]
    assert "ansible_facts['hostname'] == 'pve-lab'" in gate and "ansible_check_mode or (kiosk_display_host_approved | bool)" in gate
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["kiosk_display_host_approved"] is False and defaults["kiosk_display_state"] == "present"
    assert defaults["kiosk_display_devices"] == ["0000:64:00.1", "0000:64:00.0"], "full functions, audio unbound first"
    assert defaults["kiosk_display_rebind"] is False, "the rebind after a guest used the adapter is opt-in"
    assert any("reject('match', '^[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\\.[0-7]$')" in str(c) for c in gate), "a slot is refused"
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


ADAPTER, AUDIO = "0000:64:00.0", "0000:64:00.1"


def fake_sysfs(top):
    sysfs = top / "sys"
    for driver in ("amdgpu", "snd_hda_intel", "vfio-pci"):
        (sysfs / "bus/pci/drivers" / driver).mkdir(parents=True)
        for name in ("bind", "unbind"):
            (sysfs / "bus/pci/drivers" / driver / name).write_text("")
    for dev, driver in ((ADAPTER, "amdgpu"), (AUDIO, "snd_hda_intel")):
        (sysfs / "bus/pci/devices" / dev).mkdir(parents=True)
        bind_to(sysfs, dev, driver)
    for n, name in ((0, "(S) dummy device"), (1, "(M) frame buffer device")):
        console = sysfs / f"class/vtconsole/vtcon{n}"
        console.mkdir(parents=True)
        (console / "name").write_text(name + "\n")
        (console / "bind").write_text("1")
    return sysfs


def bind_to(sysfs, dev, driver):
    """What the kernel (or Proxmox, for vfio-pci) does after a successful bind: the device's driver link moves."""
    link = sysfs / "bus/pci/devices" / dev / "driver"
    if link.is_symlink():
        link.unlink()
    link.symlink_to(sysfs / "bus/pci/drivers" / driver)


# Stands in for the kernel behind the hook's writes (KIOSK_WRITE <path> <value>): logs each write in order, refuses a
# write to a path that is not a file (the test's failing unbind), and moves the driver links as a real unbind or bind
# does, so the give-back path reads what the kernel would show.
FAKE_KERNEL = """import os, sys
path, value = sys.argv[1], sys.argv[2]
if not os.path.isfile(path):
    sys.exit(1)
with open(os.environ["KIOSK_WRITES"], "a") as log:
    log.write(path + " " + value + "\\n")
parts = path.split("/")
if parts[-1] in ("bind", "unbind") and parts[-3] == "drivers":
    sysfs = path[: path.index("/bus/pci/drivers/")]
    link = os.path.join(sysfs, "bus/pci/devices", value, "driver")
    if os.path.islink(link):
        os.unlink(link)
    if parts[-1] == "bind":
        os.symlink(os.path.dirname(path), link)
else:
    with open(path, "w") as f:
        f.write(value)
"""


def written(sysfs, driver, name):
    writes = sysfs.parent / "writes"
    target = str(sysfs / "bus/pci/drivers" / driver / name)
    lines = writes.read_text().splitlines() if writes.exists() else []
    return [line.rsplit(" ", 1)[1] for line in lines if line.rsplit(" ", 1)[0] == target]


def clear(sysfs):
    (sysfs.parent / "writes").write_text("")


def run_hook(top, phase, config, devices=(AUDIO, ADAPTER), rebind=False):
    conf = top / "conf"
    conf.mkdir(exist_ok=True)
    (conf / "devices").write_text("# test\n" + "".join(f"{d}\n" for d in devices))
    qm = top / "qm"
    qm.write_text(f"#!/bin/sh\ncat <<'END'\n{config}\nEND\n")
    qm.chmod(0o755)
    kernel = top / "kernel"
    kernel.write_text(f"#!{sys.executable}\n" + FAKE_KERNEL)
    kernel.chmod(0o755)
    env = dict(os.environ, KIOSK_SYSFS=str(top / "sys"), KIOSK_CONF=str(conf), KIOSK_RUN=str(top / "run"),
               KIOSK_LOG=str(top / "hook.log"), KIOSK_QM=str(qm), KIOSK_REBIND="yes" if rebind else "",
               KIOSK_WRITE=str(kernel), KIOSK_WRITES=str(top / "writes"))
    return subprocess.run(["bash", str(HOOK), "356", phase], env=env, capture_output=True, text=True)


PLAIN = "boot: order=scsi0\nhookscript: local:snippets/kiosk-display.sh\nvga: std"
MAPPED = PLAIN + "\nhostpci0: mapping=kiosk-display,pcie=1,romfile=kiosk-680m-vbios.rom\nhostpci1: mapping=kiosk-display-audio,pcie=1"


def test_hook():
    with tempfile.TemporaryDirectory() as directory:
        top = Path(directory)
        sysfs = fake_sysfs(top)
        # Without the display mapping (the first stage), or with only a mapping of a similar name: nothing is touched.
        for config in (PLAIN, PLAIN + "\nhostpci0: mapping=kiosk-display-audio,pcie=1"):
            assert run_hook(top, "pre-start", config).returncode == 0
            assert not (top / "run").exists() and (sysfs / "class/vtconsole/vtcon1/bind").read_text() == "1"
            assert written(sysfs, "amdgpu", "unbind") == []
        # With it: every console is logged by name, the framebuffer one detached (not the dummy), the audio function
        # unbound first, then the adapter; both recorded.
        result = run_hook(top, "pre-start", MAPPED)
        assert result.returncode == 0, result
        assert (sysfs / "class/vtconsole/vtcon1/bind").read_text().strip() == "0"
        assert (sysfs / "class/vtconsole/vtcon0/bind").read_text() == "1"
        assert written(sysfs, "snd_hda_intel", "unbind") == [AUDIO] and written(sysfs, "amdgpu", "unbind") == [ADAPTER]
        log = (top / "hook.log").read_text()
        assert log.index(f"{AUDIO} unbound from snd_hda_intel") < log.index(f"{ADAPTER} unbound from amdgpu")
        assert "console vtcon0: (S) dummy device" in log and "console vtcon1: (M) frame buffer device" in log
        record = f"{AUDIO} snd_hda_intel\n{ADAPTER} amdgpu\n"
        assert (top / "run/drivers").read_text() == record
        # Proxmox binds both to vfio-pci; the start fails after the hook (no post-stop). The next pre-start finds them
        # on vfio-pci and keeps the record: it is never truncated.
        for dev in (AUDIO, ADAPTER):
            bind_to(sysfs, dev, "vfio-pci")
        clear(sysfs)
        assert run_hook(top, "pre-start", MAPPED).returncode == 0
        assert (top / "run/drivers").read_text() == record and (top / "run/consoles").read_text().strip().endswith("vtcon1")
        assert written(sysfs, "vfio-pci", "unbind") == [] and "already on vfio-pci (record kept)" in (top / "hook.log").read_text()
        # post-stop without the rebind: the devices stay on vfio-pci, the record stays, nothing is written to a driver.
        assert run_hook(top, "post-stop", MAPPED).returncode == 0
        assert written(sysfs, "vfio-pci", "unbind") == [] and written(sysfs, "amdgpu", "bind") == []
        assert (top / "run/drivers").read_text() == record and (sysfs / "class/vtconsole/vtcon1/bind").read_text().strip() == "0"
        assert "left on vfio-pci" in (top / "hook.log").read_text()
        # With the rebind (flag file, or KIOSK_REBIND=yes for the manual run): unbound from vfio-pci and given back in
        # reverse (the adapter first, then audio), the console reattached, the record emptied.
        assert run_hook(top, "post-stop", MAPPED, rebind=True).returncode == 0
        assert written(sysfs, "vfio-pci", "unbind") == [ADAPTER, AUDIO], "given back in reverse: the adapter, then audio"
        assert written(sysfs, "amdgpu", "bind") == [ADAPTER] and written(sysfs, "snd_hda_intel", "bind") == [AUDIO]
        log = (top / "hook.log").read_text()
        assert log.index(f"{ADAPTER} given back to amdgpu") < log.index(f"{AUDIO} given back to snd_hda_intel")
        assert (sysfs / "class/vtconsole/vtcon1/bind").read_text().strip() == "1"
        assert (top / "run/drivers").read_text() == "" and (top / "run/consoles").read_text() == ""
        # The flag file does the same as the variable; a post-stop with nothing recorded does nothing.
        clear(sysfs)
        (top / "conf/rebind").write_text("")
        assert run_hook(top, "post-stop", MAPPED).returncode == 0 and written(sysfs, "amdgpu", "bind") == []
    with tempfile.TemporaryDirectory() as directory:
        top = Path(directory)
        sysfs = fake_sysfs(top)
        # A device that is not on this host: the start is refused and what this run took is given back.
        result = run_hook(top, "pre-start", MAPPED, devices=(AUDIO, "0000:99:00.0"))
        assert result.returncode == 1
        assert written(sysfs, "snd_hda_intel", "bind") == [AUDIO], "given back"
        assert (sysfs / "class/vtconsole/vtcon1/bind").read_text().strip() == "1", "console reattached"
        assert "0000:99:00.0 is not on this host" in (top / "hook.log").read_text()
        # Every other phase does nothing.
        for phase in ("post-start", "pre-stop"):
            assert run_hook(top, phase, MAPPED).returncode == 0
    with tempfile.TemporaryDirectory() as directory:
        top = Path(directory)
        sysfs = fake_sysfs(top)
        # amdgpu refuses the unbind (a directory where the unbind file is: a write fails, even as root): the start is
        # refused, the audio function taken before it given back, the adapter never recorded.
        unbind = sysfs / "bus/pci/drivers/amdgpu/unbind"
        unbind.unlink()
        unbind.mkdir()
        assert run_hook(top, "pre-start", MAPPED).returncode == 1
        assert written(sysfs, "snd_hda_intel", "bind") == [AUDIO]
        assert ADAPTER not in (top / "run/drivers").read_text()
        assert f"{ADAPTER}: could not unbind from amdgpu: refusing to start" in (top / "hook.log").read_text()
    print("PASS: the hookscript (fake sysfs, driver links moved as Proxmox moves them): nothing without the mapping; with it "
          "the framebuffer console, then audio, then the adapter are taken into a record never truncated (a second pre-start "
          "after a failed start keeps it); post-stop leaves them on vfio-pci unless the rebind is on, then gives back in "
          "reverse; a missing device or a failing unbind refuses the start and gives back what that run took")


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
                    "## The shared module's passthrough inputs", "## Operator decision"):
        assert heading in design, heading
    for workload in ("k3s-server-03", "pg-02", "dns-02"):
        assert workload in design, workload
    # The facts the review corrected: the log the hook writes, the rebind off, never the whole slot, the generic image.
    assert "/var/log/kiosk-display-hook.log" in runbook and "/var/log/kiosk-display.log" not in runbook + design
    assert "kiosk-display-audio" in design and "kiosk-display-audio" in runbook and "debian-13-generic-amd64" in design
    assert "kiosk_display_rebind" in design and "kiosk_display_rebind" in runbook
    assert "the only moment the host's graphics driver changes" not in design and "which gives the adapter back" not in design
    print("PASS: no HA resource names the kiosk; the runbook and the design carry their required sections")


def main():
    test_root()
    test_gates()
    test_hook()
    test_vfct()
    test_no_ha_and_documents()


if __name__ == "__main__":
    main()
