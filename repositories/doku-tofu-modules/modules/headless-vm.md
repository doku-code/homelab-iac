---
title: headless-vm
description: ''
published: true
tags: []
editor: markdown
---

# headless-vm

> **Source:** doku-automation/doku-tofu-modules · commit [6951f412beaf](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/commit/6951f412beafdf0c1349eb0ced53c280383284d4/modules/headless-vm/README.md) · `modules/headless-vm/README.md` · [on v1.6.0](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/tag/v1.6.0/modules/headless-vm/README.md)

One headless Proxmox VE VM (`proxmox_virtual_environment_vm.this`) for the `bpg/proxmox` provider:
q35, VirtIO SCSI single, one VirtIO NIC (Proxmox firewall on by default), QEMU guest agent, a disk
imported from an existing `import` volume, optional empty raw data disks, and cloud-init with a static IPv4 address and one
Ed25519 key. The VM is protected by `lifecycle { prevent_destroy = true }`.

For short-lived VMs that must be destroyable, use [`headless-vm-disposable`](/repositories/doku-tofu-modules/modules/headless-vm-disposable),
which is identical apart from that guard.

## Usage

```hcl
module "runner" {
  source = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm?ref=v1.5.0"

  profile = {
    node           = "pve-core"
    vm_id          = 302
    name           = "deploy-runner-01"
    disk_datastore = "local-lvm"
    bridge         = "vmbr0"
    ipv4           = "192.0.2.32/24"
    gateway        = "192.0.2.1"
    dns_servers    = ["192.0.2.53"]
    cores          = 6
    memory         = 8192
    disk_gb        = 24
  }
  image_id       = proxmox_download_file.debian.id
  ssh_public_key = file("${path.module}/keys/admin.pub")
  tags           = ["management", "deploy-runner"]
  started        = true
  on_boot        = true
  disk_discard   = "on"
  disk_ssd       = true
  description    = "Deploy runner, managed by OpenTofu." # optional (v1.1.0+); omit to leave it unset
  # agent_timeout: omit (provider default 15m) when the image or cloud-init starts qemu-guest-agent;
  # see "Guest agent wait" below (v1.2.0+).
}
```

A complete root is in [`examples/headless-vm`](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/tag/v1.6.0/examples/headless-vm/).

## Requirements

| Name | Version |
|------|---------|
| OpenTofu | `>= 1.9.0` since v1.5.0: the `bios` validation references `var.efi_disk`, which OpenTofu 1.8.0 rejects ("Invalid reference in variable validation") and 1.9.0 accepts. The module sets no `required_version` (each root pins its engine; consumers use `>= 1.13.0`); CI tests with 1.13.9 only. |
| `bpg/proxmox` | `0.112.0` (exact) |

## Inputs

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `profile` | `object({ node = string, vm_id = number, name = string, disk_datastore = string, bridge = string, ipv4 = string, gateway = string, dns_servers = list(string), cores = number, memory = number, disk_gb = number })` | required | Placement, sizing and network. `ipv4` is CIDR notation; `memory` is MiB; `disk_gb` is GiB. `disk_datastore` also holds the cloud-init drive. |
| `image_id` | `string` | required | Volume id of the image to import (`<datastore>:import/<file>`), for example a `proxmox_download_file` id. Only read at creation (ignored afterwards). |
| `ssh_public_key` | `string` | required | One Ed25519 public key (must start with `ssh-ed25519 ` after trimming); surrounding whitespace is trimmed. |
| `tags` | `list(string)` | `[]` | Extra Proxmox tags, appended after the fixed `terraform` tag. |
| `username` | `string` | `"debian"` | Cloud-init user that receives the key. |
| `started` | `bool` | `false` | Start the VM at creation. Ignored after creation (`ignore_changes`). |
| `on_boot` | `bool` | `false` | Start the VM when the node boots. |
| `disk_discard` | `string` | `"ignore"` | `"on"` passes guest TRIM through (thin pools) or `"ignore"`. |
| `disk_ssd` | `bool` | `false` | Expose the disk to the guest as an SSD. |
| `cpu_type` | `string` | `"x86-64-v2-AES"` | QEMU CPU model. `x86-64-v2-AES` keeps guests migratable; standalone hosts may use `host`. |
| `description` | `string` | `null` | VM description (Proxmox "Notes"), passed to the provider unchanged (the provider or Proxmox VE may normalise whitespace or CRLF). `null` leaves the argument unset, exactly as in v1.0.0. The module limits it to 8192 UTF-8 bytes, stricter than Proxmox VE's 8 KiB character limit; no other restriction. Since v1.1.0. |
| `agent_timeout` | `string` | `null` | How long the provider waits for the QEMU guest agent to report an IP address (`agent.timeout`), at the end of a create or update and on every refresh of a VM whose `started` is `true`. On expiry the provider only warns. `null` leaves the argument unset (provider default `15m`), exactly as in v1.1.0. Whole hours, minutes and seconds greater than zero (`"30s"`, `"2m"`, `"1h30m"`). Since v1.2.0; see [Guest agent wait](#guest-agent-wait). |
| `disk_iothread` | `bool` | `false` | Give the OS disk (`scsi0`) its own IO thread (`disk[0].iothread`). `false` is the provider default, so the plan is unchanged from v1.2.0. Since v1.3.0. |
| `network_firewall` | `bool` | `true` | Proxmox firewall on the NIC (`network_device.firewall`). `true` is the value the module fixed up to v1.2.0. Since v1.3.0. |
| `network_queues` | `number` | `0` | VirtIO multiqueue (`network_device.queues`), a whole number from `0` (off, the provider default, unchanged from v1.2.0) to `64`. Since v1.3.0. |
| `data_disks` | `list(object({ interface = string, size = number, datastore_id = optional(string), discard = optional(string, "ignore"), ssd = optional(bool, false), iothread = optional(bool, false) }))` | `[]` | Extra empty disks with `file_format = "raw"` and no `import_from`, rendered after the OS disk in list order (`disk[1]`, `disk[2]`, …), so `disk[0]` stays the imported disk whose `import_from` is ignored. `interface` is one of `scsi1` to `scsi7`, each used once, and the list must be in ascending interface order (`scsi1` before `scsi2`, gaps allowed), so the disk indexes follow the interfaces; `size` is whole GB (at least 1); `datastore_id` null or omitted means `profile.disk_datastore`, an empty string is refused; `discard` is `"on"` or `"ignore"`. `[]` renders only the OS disk, as in v1.2.0. Since v1.3.0. |
| `serial_device` | `bool` | `false` | Add one socket serial device (`serial0`). `false` leaves `serial_device` unset, so the plan is unchanged from v1.3.0. Since v1.4.0; see [Serial console](#serial-console). |
| `bios` | `string` | `"seabios"` | VM firmware: `"seabios"` (the provider default, so the plan is unchanged from v1.4.0) or `"ovmf"` (UEFI; requires `efi_disk`, refused otherwise). Since v1.5.0; see [Passthrough guests](#passthrough-guests). |
| `efi_disk` | `object({ datastore_id = string, pre_enrolled_keys = optional(bool, false) })` | `null` | EFI vars disk, rendered as `efi_disk { datastore_id, file_format = "raw", type = "4m", pre_enrolled_keys }`. `null` renders no block. `datastore_id` must not be empty. Since v1.5.0. |
| `vga_type` | `string` | `null` | Display adapter (`vga.type`): `cirrus`, `none`, `qxl`, `qxl2`, `qxl3`, `qxl4`, `serial0` to `serial3`, `std`, `virtio`, `virtio-gl` or `vmware`. `null` renders no `vga` block (provider default `std`). Since v1.5.0. |
| `hostpci` | `list(object({ mapping = string, device = optional(string), pcie = optional(bool, false), rombar = optional(bool, true), rom_file = optional(string), xvga = optional(bool, false) }))` | `[]` | PCI passthrough by cluster resource mapping, one `hostpci` block per entry in list order. `mapping` is required and non-empty: the module never takes a raw PCI `id`. `device` is `hostpci0` to `hostpci15`, generated as `hostpci<index>` when omitted, unique within the list; at most 16 entries. `pcie`, `rombar` and `xvga` default to the provider defaults; `rom_file` is relative to `/usr/share/kvm/`. `[]` renders no block. Since v1.5.0. |
| `usb` | `list(object({ mapping = string, usb3 = optional(bool, false) }))` | `[]` | USB passthrough by cluster resource mapping, one `usb` block per entry (at most 5). `mapping` is required and non-empty: raw host ids are not supported. `[]` renders no block. Since v1.5.0. |
| `hook_script_file_id` | `string` | `null` | File id of an executable hook script (`hook_script_file_id`). `null` leaves it unset; an empty string is refused. Since v1.5.0. |

## Outputs

| Name | Description |
|------|-------------|
| `vm` | The whole `proxmox_virtual_environment_vm` resource object, for parent outputs and mocked tests. It contains sensitive provider attributes, so a root module must not output it unchanged (pick attributes instead). |

## Fixed behaviour

- `reboot_after_update = false`, `machine = "q35"`, `scsi_hardware = "virtio-scsi-single"`, `boot_order = ["scsi0"]`, `operating_system.type = "l26"`, agent enabled.
- `lifecycle`: `prevent_destroy = true`; `ignore_changes = [started, disk[0].import_from]`, so a stopped/started VM
  or a VM live-migrated to a node with its own image copy is not touched.

## Serial console

The Debian cloud image boots with `console=ttyS0`. On a VM without a serial device `serial-getty@ttyS0` then fails
and restarts every 10 seconds, which fills the journal. `serial_device = true` gives the VM the port, and
`qm terminal <vmid>` on the node then reaches a console.

Setting it on an existing VM is an in-place update. The module never reboots (`reboot_after_update = false`), so on
a running VM the provider warns that a reboot is required; the device appears after the VM's next stop and start.
Plan that for guests that matter instead of forcing it.

## Passthrough guests

`bios`, `efi_disk`, `vga_type`, `hostpci`, `usb` and `hook_script_file_id` (v1.5.0) express a guest that owns a
GPU and input devices, such as a kiosk. `machine` stays `q35`. Every default renders what v1.4.0 rendered
(`bios = "seabios"` is the provider default), so a root that does not pass them plans no changes.

```hcl
  bios     = "ovmf"
  efi_disk = { datastore_id = "local-lvm" }
  vga_type = "none"
  hostpci = [
    { mapping = "gpu", pcie = true, rom_file = "vbios.bin", xvga = true },
    { mapping = "gpu-audio", pcie = true },
  ]
  usb                 = [{ mapping = "touch-panel" }, { mapping = "touch-pen", usb3 = true }]
  hook_script_file_id = proxmox_virtual_environment_file.hook.id
```

Mappings (Datacenter, Resource Mappings) must exist in the cluster before the apply. The module accepts mappings
only: a raw `hostpci.id` ties the VM to one node and needs the root account's username and password in the
provider, not an API token.

What `bpg/proxmox` 0.112.0 does on an **existing** VM (read from the provider's `proxmoxtf/resource/vm/vm.go` and
`docs/resources/virtual_environment_vm.md` at tag v0.112.0):

- `bios` has no `ForceNew`. A change is an in-place update of the VM configuration and the provider marks a reboot
  as required; `reboot_after_update = false` here, so the VM is not rebooted. Stop the VM before changing the
  firmware and start it after, and treat a change of firmware on a VM with an installed OS as a reinstall (an OS
  installed under SeaBIOS does not boot under OVMF without an EFI boot entry).
- Adding or removing `efi_disk` is an in-place update with a required reboot. Changing the EFI disk `type` between
  two values would replace the VM (`forceNewOnEFIDiskTypeChange`); the module fixes `type = "4m"` and offers no
  input for it. Moving `efi_disk.datastore_id` moves the disk through the move-disk API.
- `hostpci`, `usb`, `vga` and `hook_script_file_id` have no `ForceNew`; changing them is an in-place update, with a
  reboot needed for the guest to see the devices. A VM with `hostpci` can only start on a node that holds the
  mapped device.
- `xvga = true` makes the provider ignore the `vga` block.

These facts are for the pinned provider version; recheck them when the pin changes.

## Guest agent wait

The agent is always enabled, so `bpg/proxmox` waits for it to report an IP address after creating a started VM
and on every refresh, by default for 15 minutes, and then only warns. A cloud image without `qemu-guest-agent`
whose agent is installed later (for example by Ansible after `tofu apply`) therefore makes every apply wait the
full 15 minutes. Such roots set `agent_timeout` short (for example `"30s"`); the agent-reported addresses in the
`vm` output (`ipv4_addresses`, …) then stay empty until a refresh after the agent runs. Leave it unset when the
image or cloud-init starts the agent. Setting it on an existing VM is an in-place update of the `agent` block that
does not reboot the VM (the provider warns that a reboot is required).

What the provider does in each case, the options considered (this input, the agent installed by cloud-init, an
image that ships it) and the recommendation are in
[docs/bpg-proxmox-agent-wait.md](/repositories/doku-tofu-modules/docs/bpg-proxmox-agent-wait).

## Tests

```sh
tofu -chdir=modules/headless-vm init -backend=false -lockfile=readonly
tofu -chdir=modules/headless-vm test
```

The tests use `mock_provider "proxmox"` (no credentials, no network to Proxmox) and plan the module through
the fixture roots in `tests/fixtures/` for a defaults-only profile (which also asserts that `description` and
`agent.timeout` stay null, as in v1.1.0, and that the disk and NIC render as in v1.2.0) and a fully overridden
profile, the `description` size limit at 8192 bytes (ASCII and multi-byte), `agent_timeout` passed as null and as a
compound duration, `disk_iothread`, `network_firewall`, `network_queues` and `data_disks` each passed with its
default and with overrides (one fixture per input), `serial_device`, and the passthrough inputs (one fixture, every
input at its default and a full override), plus the input validations.
