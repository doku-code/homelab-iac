---
id: REF-proxmox-pci-usb-mapping-and-radeon-680m-passthrough
title: Proxmox VE PCI and USB passthrough by resource mapping, and the Radeon 680M in a guest
summary: Sources on Proxmox VE resource mappings, hostpci and usb options, hookscripts, the VFCT video BIOS, and what is reported of the Radeon 680M handed to a VM
type: api-reference
status: current
importance: 3
technology: Proxmox VE, QEMU, OVMF, Linux amdgpu
version: "Proxmox VE 8.x/9.x (resource mapping since 8.0); bpg/proxmox 0.112.0; reports on PVE 8.4, kernel 6.8, QEMU 9.2"
source: https://pve.proxmox.com/wiki/PCI_Passthrough
source_authority: official
verified: 2026-12-11
created: 2026-12-11
updated: 2026-12-12
tags: [reference, external, proxmox, passthrough, gpu, usb]
related_tasks: []
related_milestones: []
related_implementations: [terraform/stacks/kiosk, ansible/roles/pve_kiosk_display, Makefile]
---

# Proxmox VE PCI and USB passthrough by resource mapping, and the Radeon 680M in a guest

## Purpose

The kiosk VM (#465, [design](../../architecture/kiosk-display.md)) receives pve-lab's Radeon 680M and the display's two
USB devices through cluster resource mappings, with a hookscript that frees the adapter at VM start. This page keeps
the facts the design rests on and labels each with its source.

## Resource mappings

- `POST /cluster/mapping/pci` (`pvesh create /cluster/mapping/pci --id <name> --map node=<node>,path=<addr>,id=<vendor:device>[,subsystem-id=…][,iommugroup=…]`):
  a cluster-wide name with one or more `--map` entries per node. `path` may omit the function (`0000:64:00`): then
  every function of the slot is passed (multifunction passthrough, as `hostpci0: 0000:64:00` does) and each is bound to
  `vfio-pci`. On pve-lab's slot 64:00 that would include the PSP and the USB4 controllers, so the kiosk maps `.0` and
  `.1` as two mappings, each by its full address. [verified: Proxmox VE API viewer, cluster/mapping/pci; PCI
  Passthrough wiki; round-2 review of #465]
- `POST /cluster/mapping/usb` (`--map node=<node>,id=<vendor:product>` or `path=<bus-port>`): one device per node entry.
  [verified: Proxmox VE API viewer, cluster/mapping/usb]
- A VM uses them as `hostpci<n>: mapping=<name>[,pcie=1][,rombar=…][,romfile=<file under /usr/share/kvm>][,x-vga=1]`
  and `usb<n>: mapping=<name>[,usb3=1]`. A non-root user needs `Mapping.Use` on `/mapping/pci/<name>` or
  `/mapping/usb/<name>` (role `PVEMappingUser`). [verified: qm(1) manual, PVE 8; Proxmox VE administration guide,
  "Resource Mapping"]
- Proxmox checks at VM start that the mapped device exists on the node with the recorded id, and refuses otherwise.
  [verified: administration guide, "Resource Mapping"]
- bpg/proxmox 0.112.0: `proxmox_virtual_environment_hardware_mapping_pci` / `_usb` resources; the VM resource's
  `hostpci { device, mapping, pcie, rom_file, rombar, xvga }`, `usb { mapping, usb3 }`, `bios`, `efi_disk`, `vga`,
  `hook_script_file_id`. [verified: provider documentation for 0.112.0]

## Hookscripts

`qm set <vmid> --hookscript <storage>:snippets/<file>`; the script is called with `<vmid> <phase>`, phases
`pre-start`, `post-start`, `pre-stop`, `post-stop`; a non-zero exit at `pre-start` aborts the start. The storage needs
the `snippets` content type. [verified: Proxmox VE administration guide, "Hookscripts"; example
`/usr/share/pve-docs/examples/guest-example-hookscript.pl`]
Proxmox binds a passed device to `vfio-pci` at start when no other driver holds it. [verified: PCI Passthrough wiki]

## The Radeon 680M (`1002:1681`) in a VM

- Reported working: Proxmox VE 8.4, kernel 6.8, QEMU 9.2, OVMF, q35, Windows 11 guest, the video BIOS read from the
  host's ACPI `VFCT` table and given as `romfile`, the HDMI audio function passed with it. A ROM from another machine
  failed; the one read on the same machine worked. [unverified: community, ogabelopes/proxmox-igpu-passthrough;
  isc30/ryzen-gpu-passthrough-proxmox; Proxmox forum thread 119178]
- The usual recipe binds the adapter to `vfio-pci` at boot (`vfio-pci ids=`, `softdep`, `video=efifb:off`); none of
  the sources hands it over at VM start on this family. [unverified: same sources]
- No function-level reset: a guest's own reboot can leave the adapter black; a full VM stop and start recovered it in
  the reports; vendor-reset does not cover this APU. [unverified: same sources]
- `VFCT` layout as Linux reads it (`amdgpu_acpi_vfct_bios`): ACPI header (36 bytes), 16-byte table UUID, `u32`
  offset of the first image, then images, each a 28-byte header (`PCIBus, PCIDevice, PCIFunction, VendorID, DeviceID,
  SSVID, SSID, Revision, ImageLength`) followed by the image (starting `55 AA`). [verified: Linux
  `drivers/gpu/drm/amd/amdgpu/amdgpu_bios.c`, `include/acpi/actbl3.h`]

## The guest's kernel

Debian's cloud images come in flavours: `genericcloud` boots `linux-image-cloud-amd64`, built for virtual hardware
without most physical-device drivers (no `amdgpu`); `generic` boots `linux-image-amd64`. Both are published with the
same date and `SHA512SUMS` (`debian-13-generic-amd64-20261116-2664.qcow2` exists, checksum recorded in the pve-media
example). The 680M's firmware for the guest driver is in `firmware-amd-graphics` (non-free-firmware).
[verified: cloud.debian.org trixie/20261116-2664 listing and SHA512SUMS, 2026-12-12; Debian cloud images README]

## Sources

| Source | Version |
|---|---|
| https://pve.proxmox.com/wiki/PCI_Passthrough | read 2026-12-11 (PVE 8/9) |
| https://pve.proxmox.com/pve-docs/pve-admin-guide.html (Resource Mapping, Hookscripts) | PVE 8.x |
| https://pve.proxmox.com/pve-docs/api-viewer/ (cluster/mapping/pci, cluster/mapping/usb) | PVE 8.x |
| https://registry.terraform.io/providers/bpg/proxmox/0.112.0/docs | 0.112.0 |
| https://cloud.debian.org/images/cloud/trixie/20261116-2664/ (listing, SHA512SUMS) | 20261116-2664 |
| https://github.com/ogabelopes/proxmox-igpu-passthrough | PVE 8.4, kernel 6.8, QEMU 9.2 |
| https://github.com/isc30/ryzen-gpu-passthrough-proxmox | Ryzen 6000/7000 iGPU, PVE 8 |
| https://forum.proxmox.com/threads/have-anyone-susscesfully-passthroughed-the-igpu-amd-radeon-680m-to-vm.119178/ | thread, 2022–2025 |
| Linux `amdgpu_bios.c` (VFCT reader) | 6.x |

## Known limitations

- Nothing above was tried on pve-lab (kernel 7.0.14): the hand-over at start, the Linux guest driver under OVMF, the
  rebind after the VM stops and `romfile` on the function-0 mapping are trial items of the design.
- No source gives the adapter back to `amdgpu` after a guest used it; the kiosk's hook does not, unless switched on.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-11 | read official documentation and the sources above | not verified against pve-lab (no run against the cluster in #465) |
| 2026-12-11 | `tests/kiosk-vm.py`: the VFCT reader on a synthetic table, the hook on a fake sysfs | pass |
| 2026-12-12 | read the Debian image listing and SHA512SUMS (generic image present; genericcloud checksum equal to the repository's) | pass |
