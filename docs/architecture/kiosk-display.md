---
title: 'Kiosk display: handing pve-lab''s graphics adapter to the kiosk VM'
description: 'The rack display''s hand-over: the Radeon 680M''s two functions given to the kiosk VM at start, alternatives, trial list, the module''s passthrough inputs, the decision text'
published: true
tags:
- architecture
- current
- kiosk
- proxmox
- passthrough
- pve-lab
editor: markdown
date: '2026-12-23T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Kiosk display: handing pve-lab's graphics adapter to the kiosk VM

> **ID:** ARCH-kiosk-display · **Type:** architecture · **Status:** current · **Updated:** 2026-12-23 · **Source:** Homelab/homelab-iac · commit [ad5d45692393](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/ad5d456923939f359303a47c43f7b7b17144bbd2/docs/architecture/kiosk-display.md) · `docs/architecture/kiosk-display.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/architecture/kiosk-display.md)
>
> **Related:** [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [Kiosk VM: migration and recovery runbook](/docs/guides/kiosk-vm) · [Proxmox VE PCI and USB passthrough by resource mapping, and the Radeon 680M in a guest](/docs/reference/external/proxmox-pci-usb-mapping-and-radeon-680m-passthrough) · [Backup and recovery](/docs/architecture/backup-and-recovery)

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
| Guests on it | `k3s-server-03`, `pg-02`, `dns-02`, all started at boot; `lab-disp-01` stopped. `infra-identity-01` (Authentik) was there at #464 and has since moved to pve-core (lead, 2026-12-12). |
| Graphics | One adapter, Radeon 680M at `0000:64:00.0` (`1002:1681`, driver `amdgpu`), alone in IOMMU group 15; its HDMI audio `0000:64:00.1` alone in group 16. AMD-Vi on (26 groups) with no kernel parameter. |
| Console | The 680M is the boot VGA and carries the host's console (`amdgpudrmfb`, 2560x720). Every physical output belongs to it: a VM that has it leaves the host with no local console. |
| Reset | `bus` (64:00.0), `pm` (64:00.1); no function-level reset. |
| Slot 64:00 | Holds more than the adapter (round-2 review): `.2` the platform security processor, `.3` and `.4` USB4 XHCI controllers, further audio functions. A mapping or `hostpci` without a function passes all of them: the kiosk names `.0` and `.1` only. |
| Video BIOS | ACPI table `VFCT` present: the image can be read from it. |
| Display | Connector `DP-2`; EDID XENEON EDGE, 2560x720 preferred, 1920x1080 and smaller. No backlight device; 17 I2C adapters (DDC/CI to try from whoever owns the adapter). |
| USB | The display's hub `1a40:0801` on bus 8 (controller `0000:65:00.4`, alone in group 23): `1b1c:1d0d` CORSAIR XENEON EDGE (HID) and `27c0:0859` wch.cn TouchScreen (HID). The two devices can be passed one by one; the controller is not needed. |
| Precedent | `igpu` on pve-management, a PCI resource mapping used by VM 100 (`make mgmt-gpu-mapping`). pve-lab once bound a workstation GPU to vfio at boot; `pve_workstation_host` retired that (no vfio configuration, no blacklist on pve-lab today). |

What follows: the only way a VM on pve-lab reaches the physical display is the Radeon 680M itself (function `.0`, with its
HDMI audio function `.1`) given to it. The operator wrote on 2026-12-12 (on #464) that pve-lab is a buffer with no
critical service and that losing its local console is accepted.

## Selected approach

**The adapter's two functions, taken from the host when the kiosk VM starts; given back only on request.** Nothing
changes at the host's boot: no kernel parameter, no initramfs, no module blacklist. Until the kiosk VM first starts with
the adapter (after every boot of pve-lab, since the VM does not start with the host until validated) the host has its
console as today. Once the VM has used the adapter, the hook leaves it on `vfio-pci` when the VM stops
(`kiosk_display_rebind` off): the adapter has no function-level reset, and `amdgpu` initialising a GPU a guest used
may hang the host's kernel, which would stop `k3s-server-03`, `pg-02` and `dns-02` with it. The console then comes back
at pve-lab's next planned boot; the operator accepts losing it. The rebind is a trial of its own, switched on only
after it (runbook).

## Structure

| Piece | What | Where |
|---|---|---|
| Resource mappings | `kiosk-display` (PCI `0000:64:00.0`, the adapter) and `kiosk-display-audio` (PCI `0000:64:00.1`, its HDMI audio), each by its full function address: never the slot, whose other functions are the PSP and the USB4 controllers. `kiosk-touch` (USB `27c0:0859`) and `kiosk-hid` (USB `1b1c:1d0d`): one USB mapping names one device per node, so the two devices are two mappings, not one `kiosk-touch`. Cluster configuration, as `igpu` is; the target never updates an existing mapping and refuses one with another path. | `make kiosk-mappings` (gated), `make kiosk-mappings-remove` |
| The VM's hardware | `hostpci0: mapping=kiosk-display,pcie=1,romfile=kiosk-680m-vbios.rom`, `hostpci1: mapping=kiosk-display-audio,pcie=1` (no `x-vga`: the virtual display stays the VM's primary console for recovery), `usb0: mapping=kiosk-hid`, `usb1: mapping=kiosk-touch`, `bios: ovmf` with an EFI disk, `machine: q35`, `vga: std` kept, `hookscript: local:snippets/kiosk-display.sh` (the hook and the ROM file only root@pam may set: `make kiosk-root-options`). From the variables `display_mapping`, `display_connector` (the inventory's `kiosk_connector`), `hook_script`, `touch_mappings` and `firmware`, null, empty and `seabios` by default: with them unset the VM names nothing of its host. A display mapping without the hook is refused (`terraform_data.display_needs_hook`): Proxmox would take the adapter from `amdgpu` with the console attached. | `terraform/stacks/kiosk` on `headless-vm` v1.5.0 ([the module's passthrough inputs](#the-shared-modules-passthrough-inputs)) |
| Guest image | `debian-13-generic-amd64` (the generic image of the same date as the other roots' genericcloud one), not `genericcloud`: the cloud image boots `linux-image-cloud-amd64`, which lacks `amdgpu` and most physical-hardware drivers. The kiosk role (#466) adds `firmware-amd-graphics`. The root refuses a genericcloud image. | `image_id`, its validation |
| Video BIOS | Read from the `VFCT` table into `/usr/share/kvm/kiosk-680m-vbios.rom` by `kiosk-vfct-rom` (the layout Linux's `amdgpu_acpi_vfct_bios` reads), checked for the 55 AA signature, replaced only when it changes. | role `pve_kiosk_display` |
| Hand-over hook | `pre-start`, only if the VM's configuration passes `mapping=kiosk-display`: logs every virtual console by name and detaches the bound framebuffer ones (on kernel 7.0 the console may instead be a DRM client: logged), unbinds `.1` from `snd_hda_intel`, then `.0` from `amdgpu`, and adds them to the record under `/run/kiosk-display` (never truncated; Proxmox then binds them to `vfio-pci`). A device missing or an unbind refused: the start is refused and what that run took is given back. `post-stop`: leaves them on `vfio-pci` and logs it, unless `/etc/kiosk-display/rebind` exists (`kiosk_display_rebind`) or `KIOSK_REBIND=yes` (a manual run): then unbinds from `vfio-pci`, binds `.0` to `amdgpu` and `.1` to `snd_hda_intel` (reverse order) and reattaches the consoles. Log: `/var/log/kiosk-display-hook.log`. | `local:snippets/kiosk-display.sh` (role) |
| Host play | Writes the hook, the device list (`/etc/kiosk-display/devices`, full functions only, in unbind order), the rebind switch, the ROM and its reader; adds `snippets` to the `local` storage's content if missing. `local` is defined once for the cluster (`storage.cfg`): that adds snippets on every node's `local`, while the marker of the change lives on pve-lab (no storage allows snippets today; `media` refuses them on purpose). `absent` removes exactly that, and refuses while a VM still names the hook. Approval variable; `--check` needs none. | `make kiosk-display-host`, `ansible/playbooks/configure-kiosk-display-host.yml` |

The device addresses live in the host's own `/etc/kiosk-display/devices` and in the mappings, never in the VM's
configuration: the VM can be restored or moved to another node and only the mappings say what it gets there.

## Key flows

- **Start** (`qm start`, the mappings set): Proxmox runs the hook's `pre-start`; the hook detaches the framebuffer
  console and unbinds `.1` then `.0` from their host drivers and records them; Proxmox checks the mappings against the
  node, binds both to `vfio-pci` and starts the guest with the ROM file. A refusal inside the hook gives back what that
  run took and the VM does not start.
- **A start that fails after the hook** (QEMU or the mapping check): Proxmox runs no `post-stop` (our reading of qemu-server, to be observed at the first failed start, not yet seen). The devices stay on
  `vfio-pci` and the record keeps them; the next `pre-start` finds them there and keeps the record. Give back by hand
  with `KIOSK_REBIND=yes /var/lib/vz/snippets/kiosk-display.sh <vmid> post-stop`, or leave them to the next boot.
- **Stop** (`qm shutdown`/`qm stop`, the guest's own power-off, `qm reboot`, the host's shutdown, a reboot by an
  apply): `post-stop` leaves the devices on `vfio-pci` (rebind off) and logs it. With the rebind on, it gives back.
- **Without the mappings** (the first stage, or the hardware absent): the hook finds no `mapping=kiosk-display` in the
  VM's configuration and does nothing; the VM runs on its virtual display.

## Constraints

- Nothing at the host's boot changes; the host play only writes files and has an exact inverse.
- Only the adapter's function `.0` and its audio function `.1`, each by its full address: in the mappings, the role's
  device list and the Make target, all checked.
- The VM's configuration names mappings only, never a host address or device id; its hardware variables are null by
  default, and with the defaults the module renders what v1.4.0 rendered (no passthrough argument).
- No rebind to the host after a guest used the adapter unless switched on after its trial.
- No HA resource, no live migration: the display is cabled to one node.
- `on_boot` stays false until the hand-over is validated, so a host boot never starts the hand-over by itself.

## Alternatives

| Alternative | What it would take | Why not chosen |
|---|---|---|
| **Bind the adapter to `vfio-pci` at boot** | `vfio-pci ids=1002:1681,1002:1640` and `softdep amdgpu pre: vfio-pci` in `/etc/modprobe.d`, the vfio modules in the initramfs, `video=efifb:off` or `nomodeset` on the kernel command line, `update-initramfs`, a reboot of pve-lab (and of its three guests' service: a PostgreSQL member, a DNS member, a k3s server). The usual recipe of the sources. | The host has no console at all from then on, whether the kiosk runs or not; recovering a host that does not come back on the network means a live USB or a GRUB edit at the keyboard. It needs a reboot of pve-lab to apply and another to undo. pve-lab already went through and retired a boot-time binding (`pve_workstation_host`). It stays the fallback if the hand-over at start proves unreliable (see the trial list), as a separate decision. |
| **A virtual display rendered by the host** | The host itself drives `DP-2` with a viewer of the VM's virtual display (SPICE/VNC client on a host session). | A graphical session and a browser-grade client on the hypervisor, the console in a window, input forwarded by the client: the host becomes a desktop. Directive AE puts the kiosk in a VM so that the hypervisor stays a hypervisor. |
| **A USB display adapter** | A DisplayLink-class adapter passed to the VM by USB mapping; the display on its output. | The XENEON EDGE takes its picture over USB-C DisplayPort alternate mode from the mini PC; a USB display adapter is new hardware (and a different cable path) that the operator did not ask for, and DisplayLink on Linux needs an out-of-tree driver in the guest. Not excluded for later if the hand-over fails; it would remove every host step. |
| **The hypervisor runs the browser** | Chromium in kiosk mode on pve-lab itself, on `amdgpu`. | Simplest technically, but a browser and a compositor on the host that runs a k3s server, a PostgreSQL member and a DNS member, outside every guest boundary, updated with the host. Refused for the same reason as the host-rendered display. |

## Known from sources, and what only a trial shows

Sources: [reference](/docs/reference/external/proxmox-pci-usb-mapping-and-radeon-680m-passthrough) (with versions).

Known from sources:

- The Radeon 680M (`1002:1681`) has been handed to Proxmox guests with OVMF and q35, the video BIOS read from the host's
  `VFCT` table as `romfile`, the audio function passed with it (Windows 11 guests, PVE 8.4, kernel 6.8). A ROM from
  another machine did not work for one user; the one read on the same machine did.
- The adapter has no function-level reset. A guest that reboots itself can leave it un-initialised (black screen); a
  full stop and start of the VM recovered it in the reported cases. The vendor-reset module does not list this APU.
- Every source binds the adapter to `vfio-pci` at boot; none hands it over at VM start or gives it back to `amdgpu`
  afterwards. A rebind of `amdgpu` to a GPU a guest used, without a reset, is where a host hang would come from.
- Once the adapter is a guest's, the host has no local output; Proxmox binds a device to `vfio-pci` itself at VM start
  if it is free, which is why the hook only frees it.
- A mapping or `hostpci` path without a function passes every function of the slot (Proxmox's multifunction
  passthrough): the reason both mappings name a full function.
- Debian's genericcloud images boot the cloud kernel flavour, built without most physical-hardware drivers; the
  generic images boot `linux-image-amd64`.

Only a trial on pve-lab will show, in this order (the runbook's validation):

1. **Rehearsal without a VM**, over SSH with `dmesg -w` watched in a second session: detach the framebuffer console,
   unbind `.1` then `.0`, bind both to `vfio-pci`; no rebind. Shows whether `amdgpu` lets the adapter go while it drives
   the console on kernel 7.0, and whether the console is an fbcon vtconsole or a DRM client. pve-lab then stays without
   a console until its next boot.
2. Whether the Debian 13 guest's `amdgpu` (generic kernel, `firmware-amd-graphics`) initialises the adapter from the
   ROM file under OVMF and drives `DP-2` at 2560x720. **Observed (2026-12-12, #538):** it does. With
   `firmware-amd-graphics` 20250410-2 the SMU initialises (amdgpu 3.61.0); without it amdgpu fails at sdma and vcn.
   The guest has two DRM cards, the virtual `vga: std` (bochs, no render node) and amdgpu, in either order: Cage on the
   wrong one cannot enable DP-2 (`wlr-randr` fails: "failed to apply configuration") and the picture goes to
   `Virtual-1`. The kiosk role gives Cage the amdgpu card alone, by a udev link and `WLR_DRM_DEVICES`. The Debian
   generic image ships `/boot/efi/EFI/BOOT/BOOTX64.EFI`, so a VM first started under SeaBIOS boots under OVMF. QEMU logs
   "failed to reset PCI device 0000:64:00.0 ... trying to continue" at every start; vfio's own reset then succeeds
   (expected). Proxmox lets only `root@pam` set the `hookscript` and a `romfile`: `make kiosk-root-options`.
3. What the guest's own reboot does (no FLR): the kiosk role (#466) should power off rather than reboot the guest; the
   runbook stops and starts it.
4. Only if the operator wants the console back without a reboot: whether `amdgpu` takes the adapter back after the VM
   stopped (`KIOSK_REBIND=yes`, once, watched). Not needed: without it the console returns at the next boot.
5. The touch device and the display's HID in the guest, and DDC/CI brightness from the guest. **Observed (#538):**
   the touch controller `27c0:0859` is on USB only while the display has a signal; with the VM stopped it disconnects
   and `qm start` refuses its mapping ("USB Mapping invalid (hardware probably changed)"). The VM is started without
   the touch mapping, which is hot-plugged once Cage drives DP-2 (runbook, "Touch at a cold start"). The HID
   `1b1c:1d0d` stays present. **Open:** a mechanism that makes the cold start need no hand step.

## The shared module's passthrough inputs

The root uses `doku-tofu-modules` `headless-vm` (v1.5.0 or later: its passthrough inputs, #504; the pinned release is in `main.tf`; `tests/collection-adoption.py` refuses a new inline
VM root), which added the passthrough inputs the kiosk needs; v1.4.0 had none of them. The root maps its variables to
them (`local.hardware` in `main.tf`):

| Need | Module input (v1.5.0) | The kiosk's value in the second stage | With the defaults |
|---|---|---|---|
| UEFI | `bios`, `efi_disk` (rendered `type = "4m"`, `raw`) | `bios = "ovmf"`, `efi_disk = { datastore_id = <disk_datastore>, pre_enrolled_keys = false }` (Secure Boot off) | `seabios`, no EFI disk |
| The virtual display beside the adapter | `vga_type` | `"std"`, named explicitly while the adapter is passed (no `xvga`, which would make the provider ignore it) | no `vga` block (provider default `std`) |
| PCI by mapping | `hostpci` (list; `device` generated `hostpci<n>`) | `{ mapping = "kiosk-display", pcie = true, rom_file = "kiosk-680m-vbios.rom" }`, `{ mapping = "kiosk-display-audio", pcie = true }` | none |
| USB by mapping | `usb` | `kiosk-touch`, `kiosk-hid` (`usb3 = false`) | none |
| The hand-over hook | `hook_script_file_id` | `local:snippets/kiosk-display.sh` | unset |

What bpg/proxmox 0.112.0 does on the existing VM (the module's README, "Passthrough guests", read from the provider at
that tag): every one of these is an in-place update, none replaces the VM; `bios` and the EFI disk need the VM stopped
(the module sets no reboot after an update), and a guest installed under SeaBIOS boots under OVMF only if it has a
UEFI boot loader; the new devices are seen by the guest only after a stop and start. Hence the runbook's order: the
firmware alone, applied with the VM stopped and its boot checked, then the passthrough values, applied with the VM
stopped, then a deliberate `qm start`. The one precondition left in the root refuses a display mapping without the
hook (`terraform_data.display_needs_hook`).

## Operator decision

The text of the decision the lead files for the operator (directive AE, section 12). The operator approved the host
change for the hand-over on 2026-12-12 (on #464) and accepts losing pve-lab's local console; this text is what that
approval covers. Nothing below runs before the decision.

1. **Exact changes.** On the cluster: PCI mappings `kiosk-display` (pve-lab `0000:64:00.0`) and `kiosk-display-audio`
   (`0000:64:00.1`), USB mappings `kiosk-touch` (`27c0:0859`) and `kiosk-hid` (`1b1c:1d0d`), usable by the automation
   token (`make kiosk-mappings`). On pve-lab: `/etc/kiosk-display/devices`, `/usr/local/sbin/kiosk-vfct-rom`,
   `/usr/share/kvm/kiosk-680m-vbios.rom` (read from the firmware's VFCT table), `/var/lib/vz/snippets/kiosk-display.sh`,
   no `/etc/kiosk-display/rebind`, and `snippets` added to the `local` storage's content types if missing (a
   cluster-wide `storage.cfg` change) (`make kiosk-display-host`). On the VM (the root on `headless-vm` v1.5.0): the two adapter
   functions, the two USB devices, UEFI, the hook, applied with the VM stopped. No kernel parameter, initramfs, module
   configuration or reboot of pve-lab.
2. **Why each.** The mappings name the two functions for any node without putting host addresses in the VM, and never
   the whole slot (its PSP and USB4 controllers stay the host's). The ROM: an integrated adapter has no option ROM of its
   own, and the guest's driver needs the image. The hook: Proxmox can bind the adapter to vfio only once the host's
   driver and console have let it go, and it keeps the record of what it took. No rebind: a GPU a guest used, without a
   reset, is the likeliest way to hang the host's kernel. UEFI: the guest initialises the adapter from its ROM under
   OVMF in every reported case.
3. **Expected impact.** From the kiosk VM's first start with the adapter, pve-lab has no local console until its next
   boot, whether the VM runs or not: stopping the VM leaves the adapter on `vfio-pci`. The host's graphics driver
   changes at the rehearsal and at that first start; a start that fails after the hook also leaves the adapter on
   `vfio-pci`. Each change is an `amdgpu` unbind on a running host: a driver fault there could hang pve-lab.
4. **Affected workloads.** `k3s-server-03`, `pg-02` and `dns-02` keep running; none uses the adapter. The risk to them is
   a host driver fault at the rehearsal or the first start (trial items 1 and 2): a hang of pve-lab would stop all three
   (one k3s server of three, one PostgreSQL member of three, one DNS member of two). `infra-identity-01` (Authentik) is
   no longer on pve-lab. The rehearsal is done at a time the operator chooses.
5. **Recovery access.** No IPMI: SSH to `192.168.0.16` is the only remote path, and it does not depend on the console.
   Before the rehearsal: confirm SSH to pve-lab from two sessions (one running `dmesg -w`), the kiosk VM's serial
   console (`qm terminal`) and its virtual display in the Proxmox web interface. If pve-lab stops answering, only the
   power button and a keyboard at the rack remain.
6. **Rollback.** Stop the VM (the adapter stays on `vfio-pci`); plan the root with the hardware variables back to null
   and apply; `make kiosk-display-host KIOSK_DISPLAY_STATE=absent`; `make kiosk-mappings-remove`. The host's console
   comes back at pve-lab's next boot, at a time the operator chooses (no boot configuration was changed). A rebind
   without a reboot is possible (`KIOSK_REBIND=yes … post-stop`) but is trial item 4, not the rollback.
7. **Physical actions.** None for the hand-over (the cable stays in pve-lab). The operator is at the rack, or reachable,
   for the rehearsal and the first start in case pve-lab needs its power button; watches the display at the first start
   and touches it to check input; and accepts that the rack's screen no longer shows pve-lab's console afterwards.

## Integration contract

| Item | State |
|---|---|
| NetBox | `iac_roots` entry `kiosk` (marked `unapplied`), role `kiosk`, its provisioning context and inventory group; the proposed slot in the range description. Synced by `make netbox-*` after the apply. |
| Monitoring agent | Open, with the kiosk role (#466): the group `kiosk` joins `configure-observability-agents.yml`'s hosts when the role's playbook exists. |
| Backup | None needed: nothing on the VM is not in Git (matrix row in [backup and recovery](/docs/architecture/backup-and-recovery)). Open until the VM exists: its entry under `excluded` in `services/pbs/backup-jobs.yaml`. |
| Documentation | This design, the [runbook](/docs/guides/kiosk-vm), the reference. |
| Renovate | The root joins the doku-tofu-modules and provider components (`renovate.json`, `services/renovate`). |
| Homepage card | None: no web interface and no test demands one (an internal device, not a service). |
| Authentication | None on the VM (SSH key only); the Grafana identity is #467's. |
| High availability | None, on purpose: the VM can only show the display on the node the cable is plugged into ([runbook](/docs/guides/kiosk-vm#no-high-availability)). |
