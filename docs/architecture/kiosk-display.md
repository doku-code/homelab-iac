---
id: ARCH-kiosk-display
title: "Kiosk display: handing pve-lab's graphics adapter to the kiosk VM"
summary: "Design of the rack display's hand-over: the Radeon 680M given whole to the kiosk VM at its start, alternatives evaluated, what only a trial shows, the module gap, the operator's decision text"
type: architecture
status: current
importance: 3
created: 2026-12-11
updated: 2026-12-11
tags: [architecture, kiosk, proxmox, passthrough, pve-lab]
component: kiosk
topics: [gpu-passthrough, resource-mapping, vfio, hookscript, vfct, rack-display]
related: [ADR-020, ADR-008, GUIDE-kiosk-vm, REF-proxmox-pci-usb-mapping-and-radeon-680m-passthrough, ARCH-backup-and-recovery]
related_decisions: [ADR-020, ADR-008]
related_implementations: [terraform/stacks/kiosk, ansible/roles/pve_kiosk_display, ansible/playbooks/configure-kiosk-display-host.yml, tests/kiosk.py]
source_paths: [terraform/stacks/kiosk, ansible/roles/pve_kiosk_display, Makefile]
---

# Kiosk display: handing pve-lab's graphics adapter to the kiosk VM

## Overview

The operator's directive AE (work package #464): a small VM drives the Corsair XENEON EDGE touchscreen
(2560x720, one USB-C cable into `pve-lab`) and shows a Grafana playlist. This document is the design of the one hard
part, getting the picture from a VM onto a display that is plugged into the host. The VM (`terraform/stacks/kiosk`),
the kiosk's software (#466) and Grafana's side (#467) are built and deployed before any of this touches the host: the
VM runs on its virtual display until the operator decides the host steps below.

## Findings

Read by the lead on pve-lab, read-only (#464):

| What | Finding |
|---|---|
| Host | AMD Ryzen 7 6800H mini PC, 28 GB, `local-lvm` 355 GB free, kernel 7.0.14-33-pve, UEFI with GRUB (`quiet` only), Secure Boot off. No IPMI: SSH on `vmbr0` is the only remote path. |
| Guests on it | `k3s-server-03`, `infra-identity-01` (Authentik), `pg-02`, `dns-02`, all started at boot; `lab-disp-01` stopped. |
| Graphics | One adapter, Radeon 680M at `0000:64:00.0` (`1002:1681`, driver `amdgpu`), alone in IOMMU group 15; its HDMI audio `0000:64:00.1` alone in group 16. AMD-Vi on (26 groups) with no kernel parameter. |
| Console | The 680M is the boot VGA and carries the host's console (`amdgpudrmfb`, 2560x720). Every physical output belongs to it: a VM that has it leaves the host with no local console. |
| Reset | `bus` (64:00.0), `pm` (64:00.1); no function-level reset. |
| Video BIOS | ACPI table `VFCT` present: the image can be read from it. |
| Display | Connector `DP-2`; EDID XENEON EDGE, 2560x720 preferred, 1920x1080 and smaller. No backlight device; 17 I2C adapters (DDC/CI to try from whoever owns the adapter). |
| USB | The display's hub `1a40:0801` on bus 8 (controller `0000:65:00.4`, alone in group 23): `1b1c:1d0d` CORSAIR XENEON EDGE (HID) and `27c0:0859` wch.cn TouchScreen (HID). The two devices can be passed one by one; the controller is not needed. |
| Precedent | `igpu` on pve-management, a PCI resource mapping used by VM 100 (`make mgmt-gpu-mapping`). pve-lab once bound a workstation GPU to vfio at boot; `pve_workstation_host` retired that (no vfio configuration, no blacklist on pve-lab today). |

What follows: the only way a VM on pve-lab reaches the physical display is the whole Radeon 680M given to it.

## Selected approach

**The whole adapter, handed over when the kiosk VM starts and given back when it stops.** Nothing changes at the
host's boot: no kernel parameter, no initramfs, no module blacklist. Whenever the kiosk VM is not running with the
adapter (after every boot of pve-lab, since the VM does not start with the host until validated) the host has its
console as today.

## Structure

| Piece | What | Where |
|---|---|---|
| Resource mappings | `kiosk-display` (PCI, path `0000:64:00` without a function: every function of the adapter, the audio one included), `kiosk-touch` (USB `27c0:0859`) and `kiosk-hid` (USB `1b1c:1d0d`). One USB mapping names one device per node, so the two USB devices are two mappings, not one `kiosk-touch` as first written. Cluster configuration, as `igpu` is. | `make kiosk-mappings` (gated), `make kiosk-mappings-remove` |
| The VM's hardware | `hostpci0: mapping=kiosk-display,pcie=1,romfile=kiosk-680m-vbios.rom` (no `x-vga`: the virtual display stays the VM's primary console for recovery), `usb0: mapping=kiosk-touch`, `usb1: mapping=kiosk-hid`, `bios: ovmf` with an EFI disk, `machine: q35`, `vga: std` kept, `hookscript: local:snippets/kiosk-display.sh`. All from variables that are null by default: with them unset the VM names nothing of its host. | `terraform/stacks/kiosk` (second stage: see [What the shared module lacks](#what-the-shared-module-lacks)) |
| Video BIOS | Read from the `VFCT` table into `/usr/share/kvm/kiosk-680m-vbios.rom` by `kiosk-vfct-rom` (the layout Linux's `amdgpu_acpi_vfct_bios` reads), checked for the 55 AA signature, replaced only when it changes. | role `pve_kiosk_display` |
| Hand-over hook | `pre-start`: only if the VM's configuration passes `mapping=kiosk-display`, detach the framebuffer console, unbind both functions from `amdgpu` and `snd_hda_intel`, record what was taken (Proxmox then binds them to `vfio-pci` itself). `post-stop`: unbind from `vfio-pci`, bind the recorded drivers, reattach the console. A device missing from the host refuses the start and gives back what was taken. | `local:snippets/kiosk-display.sh` (role) |
| Host play | Writes the hook, the device list (`/etc/kiosk-display/devices`), the ROM and its reader; lets the `local` storage hold snippets if it does not, recording that it did. `absent` removes exactly that, and refuses while a VM still names the hook. Approval variable; `--check` needs none. | `make kiosk-display-host`, `ansible/playbooks/configure-kiosk-display-host.yml` |

The device addresses live in the host's own `/etc/kiosk-display/devices` and in the mappings, never in the VM's
configuration: the VM can be restored or moved to another node and only the mappings say what it gets there.

## Key flows

- **Start** (`qm start`, the mappings set): Proxmox runs the hook's `pre-start`; the hook detaches the framebuffer
  console and unbinds `0000:64:00.0` and `.1` from `amdgpu` and `snd_hda_intel`, records them in
  `/run/kiosk-display/`; Proxmox checks the mappings against the node, binds the functions to `vfio-pci` and starts the
  guest with the ROM file. A refusal at any step gives back what was taken and the VM does not start.
- **Stop** (`qm shutdown`/`qm stop`, and a guest's own power-off): `post-stop` unbinds from `vfio-pci`, binds the
  recorded drivers and reattaches the console; what `amdgpu` refuses is logged and waits for the host's next boot.
- **Without the mappings** (the first stage, or the hardware absent): the hook finds no `mapping=kiosk-display` in the
  VM's configuration and does nothing; the VM runs on its virtual display.

## Constraints

- Nothing at the host's boot changes; the host play only writes files and has an exact inverse.
- The VM's configuration names mappings only, never a host address or device id; its hardware variables are null by
  default and the root refuses them until the shared module carries the inputs.
- No HA resource, no live migration: the display is cabled to one node.
- `on_boot` stays false until the hand-over is validated, so a host boot never starts the hand-over by itself.

## Alternatives

| Alternative | What it would take | Why not chosen |
|---|---|---|
| **Bind the adapter to `vfio-pci` at boot** | `vfio-pci ids=1002:1681,1002:1640` and `softdep amdgpu pre: vfio-pci` in `/etc/modprobe.d`, the vfio modules in the initramfs, `video=efifb:off` or `nomodeset` on the kernel command line, `update-initramfs`, a reboot of pve-lab (and of its four guests' service: Authentik, a PostgreSQL member, a DNS member, a k3s server). The usual recipe of the sources. | The host has no console at all from then on, whether the kiosk runs or not; recovering a host that does not come back on the network means a live USB or a GRUB edit at the keyboard. It needs a reboot of the host that runs Authentik to apply and another to undo. pve-lab already went through and retired a boot-time binding (`pve_workstation_host`). It stays the fallback if the hand-over at start proves unreliable (see the trial list), as a separate decision. |
| **A virtual display rendered by the host** | The host itself drives `DP-2` with a viewer of the VM's virtual display (SPICE/VNC client on a host session). | A graphical session and a browser-grade client on the hypervisor, the console in a window, input forwarded by the client: the host becomes a desktop. Directive AE puts the kiosk in a VM so that the hypervisor stays a hypervisor. |
| **A USB display adapter** | A DisplayLink-class adapter passed to the VM by USB mapping; the display on its output. | The XENEON EDGE takes its picture over USB-C DisplayPort alternate mode from the mini PC; a USB display adapter is new hardware (and a different cable path) that the operator did not ask for, and DisplayLink on Linux needs an out-of-tree driver in the guest. Not excluded for later if the hand-over fails; it would remove every host step. |
| **The hypervisor runs the browser** | Chromium in kiosk mode on pve-lab itself, on `amdgpu`. | Simplest technically, but a browser and a compositor on the host that runs Authentik, outside every guest boundary, updated with the host. Refused for the same reason as the host-rendered display. |

## Known from sources, and what only a trial shows

Sources: [reference](../reference/external/proxmox-pci-usb-mapping-and-radeon-680m-passthrough.md) (with versions).

Known from sources:

- The Radeon 680M (`1002:1681`) has been handed to Proxmox guests with OVMF and q35, the video BIOS read from the host's
  `VFCT` table as `romfile`, the audio function passed with it (Windows 11 guests, PVE 8.4, kernel 6.8). A ROM from
  another machine did not work for one user; the one read on the same machine did.
- The adapter has no function-level reset. A guest that reboots itself can leave it un-initialised (black screen); a
  full stop and start of the VM recovered it in the reported cases. The vendor-reset module does not list this APU.
- Once the adapter is a guest's, the host has no local output; Proxmox binds a device to `vfio-pci` itself at VM start
  if it is free, which is why the hook only frees it.
- A resource mapping's path without a function maps the whole device (the attributes of its first function).

Only a trial on pve-lab will show (the runbook's validation lists the order):

1. Whether `amdgpu` lets the adapter go while it drives the console, with the framebuffer console detached first, on
   kernel 7.0 (the sources unbind at boot, not at run time).
2. Whether the Debian 13 guest's `amdgpu` initialises the adapter from the ROM file under OVMF, and drives `DP-2` at
   2560x720.
3. What the guest's own reboot does (no FLR): the kiosk role (#466) should stop rather than reboot the guest; the
   runbook says how to stop and start it.
4. Whether `amdgpu` on the host takes the adapter back after the VM stops. If not, the host stays without a console
   until its next boot: harmless to its services (SSH is the remote path), and the reason the console "comes back
   whenever the VM is not started" holds only after a reboot in that case.
5. Whether `romfile` on a whole-device mapping is applied to the first function only (as wanted) or refused; the
   fallback is two PCI mappings, one per function, with the ROM on the first.
6. The touch device and the display's HID in the guest, and DDC/CI brightness from the guest.

## What the shared module lacks

The root uses `doku-tofu-modules` `headless-vm` v1.4.0 (`tests/collection-adoption.py` refuses a new inline VM root).
v1.4.0 fixes `machine = "q35"` but has no input for:

| Needed | bpg/proxmox 0.112.0 argument | Proposed module input (default keeps every plan unchanged) |
|---|---|---|
| UEFI | `bios`, `efi_disk { datastore_id, file_format, type = "4m", pre_enrolled_keys = false }` | `bios = "seabios"`; `efi_disk = null` (object: datastore, pre-enrolled keys) |
| Keep a virtual display beside the adapter | `vga { type }` | `vga_type = null` (provider default) |
| PCI by mapping | `hostpci { device, mapping, pcie, rombar, rom_file, xvga }` | `hostpci = []` (list of objects: device, mapping, pcie, rom_file, xvga) |
| USB by mapping | `usb { mapping, usb3 }` | `usb = []` (list of objects: mapping, usb3) |
| The hand-over hook | `hook_script_file_id` | `hook_script_file_id = null` |

Until a module release carries them, the root's variables `display_mapping`, `touch_mappings` and `firmware` exist
with null, empty and `seabios` defaults, and a precondition refuses any other value with this reason. The first stage
(the VM on its virtual display) needs none of them. Discovered work for the module is filed with this work package.

## Operator decision

The text of the decision the lead files for the operator (directive AE, section 12). Nothing below runs before it.

1. **Exact changes.** On the cluster: PCI mapping `kiosk-display` (pve-lab `0000:64:00`, every function) and USB
   mappings `kiosk-touch` (`27c0:0859`) and `kiosk-hid` (`1b1c:1d0d`), usable by the automation token
   (`make kiosk-mappings`). On pve-lab: `/etc/kiosk-display/devices`, `/usr/local/sbin/kiosk-vfct-rom`,
   `/usr/share/kvm/kiosk-680m-vbios.rom` (read from the firmware's VFCT table), `/var/lib/vz/snippets/kiosk-display.sh`,
   and `snippets` added to the `local` storage's content types if missing (`make kiosk-display-host`). On the VM, after
   a module release: the adapter, the two USB devices, UEFI, the hook. No kernel parameter, initramfs, module
   configuration or reboot of pve-lab.
2. **Why each.** The mappings name the devices for any node without putting host addresses in the VM. The ROM: an
   integrated adapter has no option ROM of its own, and the guest's driver needs the image. The hook: Proxmox can bind
   the adapter to vfio only once the host's driver and console have let it go, and gives nothing back by itself.
   UEFI: the guest initialises the adapter from its ROM under OVMF in every reported case.
3. **Expected impact.** While the kiosk VM runs with the adapter, pve-lab has no local console (screen and keyboard
   at the rack show the kiosk). When it stops, the console comes back if `amdgpu` takes the adapter back, otherwise at
   the next boot of pve-lab. Starting and stopping the kiosk VM is the only moment the host's graphics driver changes.
4. **Affected workloads.** `k3s-server-03`, `infra-identity-01` (Authentik), `pg-02` and `dns-02` keep running; none
   uses the adapter. The risk to them is a host driver fault at the hand-over (trial items 1 and 4): a hang of pve-lab
   would stop all four (one k3s server of three, one PostgreSQL member of three, one DNS member of two; Authentik has
   no second instance). The trial is therefore done at a time the operator chooses, with the Authentik outage window
   accepted.
5. **Recovery access.** No IPMI: SSH to `192.168.0.16` is the only remote path, and it does not depend on the
   console. Before the first hand-over: confirm SSH to pve-lab and to the kiosk VM, the kiosk's serial console
   (`qm terminal`) and the virtual display in the Proxmox web interface. If pve-lab stops answering, only the power
   button and a keyboard at the rack remain.
6. **Rollback.** Stop the VM (`qm stop`), which gives the adapter back; plan the root with the hardware variables back
   to null and apply; `make kiosk-display-host KIOSK_DISPLAY_STATE=absent`; `make kiosk-mappings-remove`. If the host
   console stays black, a reboot of pve-lab at a chosen time restores it (no boot configuration was changed).
7. **Physical actions.** None for the hand-over (the cable stays in pve-lab). The operator watches the display at the
   first start, touches it to check input, and is at the rack (or reachable) for the first trial in case pve-lab
   needs its power button.

## Integration contract

| Item | State |
|---|---|
| NetBox | `iac_roots` entry `kiosk` (marked `unapplied`), role `kiosk`, its provisioning context and inventory group; the proposed slot in the range description. Synced by `make netbox-*` after the apply. |
| Monitoring agent | Open, with the kiosk role (#466): the group `kiosk` joins `configure-observability-agents.yml`'s hosts when the role's playbook exists. |
| Backup | None needed: nothing on the VM is not in Git (matrix row in [backup and recovery](backup-and-recovery.md)). Open until the VM exists: its entry under `excluded` in `services/pbs/backup-jobs.yaml`. |
| Documentation | This design, the [runbook](../guides/kiosk-vm.md), the reference. |
| Renovate | The root joins the doku-tofu-modules and provider components (`renovate.json`, `services/renovate`). |
| Homepage card | None: no web interface and no test demands one (an internal device, not a service). |
| Authentication | None on the VM (SSH key only); the Grafana identity is #467's. |
| High availability | None, on purpose: the VM can only show the display on the node the cable is plugged into ([runbook](../guides/kiosk-vm.md#no-high-availability)). |
