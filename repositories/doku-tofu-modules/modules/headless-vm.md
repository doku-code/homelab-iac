---
title: headless-vm
description: ''
published: true
tags: []
editor: markdown
---

# headless-vm

> **Source:** doku-automation/doku-tofu-modules · commit [a13b0a54412c](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/commit/a13b0a54412c07e89b2116868f01f3630098ffab/modules/headless-vm/README.md) · `modules/headless-vm/README.md` · [on v1.0.0](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/tag/v1.0.0/modules/headless-vm/README.md)

One headless Proxmox VE VM (`proxmox_virtual_environment_vm.this`) for the `bpg/proxmox` provider:
q35, VirtIO SCSI single, one VirtIO NIC with the Proxmox firewall on, QEMU guest agent, a disk
imported from an existing `import` volume, and cloud-init with a static IPv4 address and one
Ed25519 key. The VM is protected by `lifecycle { prevent_destroy = true }`.

For short-lived VMs that must be destroyable, use [`headless-vm-disposable`](/repositories/doku-tofu-modules/modules/headless-vm-disposable),
which is identical apart from that guard.

## Usage

```hcl
module "runner" {
  source = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm?ref=v1.0.0"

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
}
```

A complete root is in [`examples/headless-vm`](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/tag/v1.0.0/examples/headless-vm/).

## Requirements

| Name | Version |
|------|---------|
| OpenTofu | no constraint in the module; each root pins its engine (consumers use `>= 1.13.0`) |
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

## Outputs

| Name | Description |
|------|-------------|
| `vm` | The whole `proxmox_virtual_environment_vm` resource object, for parent outputs and mocked tests. It contains sensitive provider attributes, so a root module must not output it unchanged (pick attributes instead). |

## Fixed behaviour

- `reboot_after_update = false`, `machine = "q35"`, `scsi_hardware = "virtio-scsi-single"`, `boot_order = ["scsi0"]`, `operating_system.type = "l26"`, agent enabled.
- `lifecycle`: `prevent_destroy = true`; `ignore_changes = [started, disk[0].import_from]`, so a stopped/started VM
  or a VM live-migrated to a node with its own image copy is not touched.

## Tests

```sh
tofu -chdir=modules/headless-vm init -backend=false -lockfile=readonly
tofu -chdir=modules/headless-vm test
```

The tests use `mock_provider "proxmox"` (no credentials, no network to Proxmox) and plan the module through
the fixture roots in `tests/fixtures/` for a defaults-only profile and a fully overridden profile, plus
the input validations.
