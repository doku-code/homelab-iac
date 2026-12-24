---
title: lxc-container-host-mounts
description: ''
published: true
tags: []
editor: markdown
---

# lxc-container-host-mounts

> **Source:** doku-automation/doku-tofu-modules · commit [6951f412beaf](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/commit/6951f412beafdf0c1349eb0ced53c280383284d4/modules/lxc-container-host-mounts/README.md) · `modules/lxc-container-host-mounts/README.md` · [on v1.6.0](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/tag/v1.6.0/modules/lxc-container-host-mounts/README.md)

One unprivileged Proxmox VE LXC container (`proxmox_virtual_environment_container.this`) for the `bpg/proxmox`
provider: one rootfs disk, one `eth0` interface with a static IPv4 address and gateway, DNS servers, and one
Ed25519 key for root, **for containers whose bind mounts and device passthrough are managed on the host**: it
also ignores `mount_point` and `device_passthrough`. Otherwise it is identical to
[`lxc-container`](/repositories/doku-tofu-modules/modules/lxc-container), the container counterpart of [`headless-vm`](/repositories/doku-tofu-modules/modules/headless-vm): the `profile` object,
`tags`, `ssh_public_key`, `started`, `on_boot` and `description` mean the same in both modules.

The container is **not** protected by `prevent_destroy`: a deliberate removal stays a plain destroy, and the roots
that own live containers guard their plans against an unwanted one.

## Which module

| Module | Use for | `ignore_changes` |
|--------|---------|------------------|
| [`lxc-container`](/repositories/doku-tofu-modules/modules/lxc-container) | **Default.** Containers whose whole configuration is in the root. A mount point or device added on the host shows up in the plan (as its removal), so it cannot go unnoticed. | `started`, `operating_system[0].template_file_id`, `initialization[0].user_account` |
| [`lxc-container-host-mounts`](/repositories/doku-tofu-modules/modules/lxc-container-host-mounts) | Containers whose bind mounts and device passthrough are managed on the host (out of band), for example the media containers. | the same, plus `mount_point`, `device_passthrough` |

Both modules are identical apart from that one `ignore_changes` line (a lifecycle setting cannot come from a
variable); `scripts/check-lxc-variant-drift.sh` enforces it in CI. Neither offers an input for mount points or
devices. Moving a container between the two keeps its inputs; only the `source` changes (plus a `moved` block if
the module call is renamed).

## Usage

```hcl
module "media" {
  source = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/lxc-container-host-mounts?ref=vX.Y.Z"

  profile = {
    node           = "pve-core"
    vm_id          = 230
    name           = "media-01" # also the container hostname
    disk_datastore = "local-lvm"
    bridge         = "vmbr0"
    ipv4           = "192.0.2.30/24"
    gateway        = "192.0.2.1"
    dns_servers    = ["192.0.2.53"]
    cores          = 1
    memory         = 512
    swap           = 512
    disk_gb        = 8
  }
  template_file_id = proxmox_download_file.debian_ct.id # local:vztmpl/debian-13-standard_….tar.zst
  ssh_public_key   = file("${path.module}/keys/admin.pub")
  tags             = ["media"]
  # started, on_boot, network_firewall and nesting default to true; os_type defaults to "debian".
}

output "media_inventory" {
  value = {
    host = module.media.container.initialization[0].hostname
    ipv4 = split("/", module.media.container.initialization[0].ip_config[0].ipv4[0].address)[0]
  }
}
```

A complete root (of `lxc-container`; only the `source` differs) is in
[`examples/lxc-container`](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/tag/v1.6.0/examples/lxc-container/).

## Requirements

| Name | Version |
|------|---------|
| OpenTofu | no constraint in the module (no cross-variable validation; `validate` passes with 1.8.0); each root pins its engine (consumers use `>= 1.13.0`); CI tests with 1.13.9 only. |
| `bpg/proxmox` | `0.112.0` (exact) |

## Inputs

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `profile` | `object({ node = string, vm_id = number, name = string, disk_datastore = string, bridge = string, ipv4 = string, gateway = string, dns_servers = list(string), cores = number, memory = number, swap = number, disk_gb = number })` | required | Placement, sizing and network, as in `headless-vm` plus `swap`. `name` is the container hostname (`initialization.hostname`); `ipv4` is CIDR notation; `memory` and `swap` are MiB; `disk_gb` is GiB of the rootfs on `disk_datastore`. |
| `template_file_id` | `string` | required | Volume id of the OS template (`<datastore>:vztmpl/<file>`), for example a `proxmox_download_file` id. Only read at creation (ignored afterwards). |
| `ssh_public_key` | `string` | required | One Ed25519 public key (must start with `ssh-ed25519 ` after trimming); surrounding whitespace is trimmed. No password is set. Only read at creation (ignored afterwards, see "Rotating the SSH key"). |
| `tags` | `list(string)` | `[]` | Extra Proxmox tags, appended after the fixed `terraform` tag. |
| `started` | `bool` | `true` | Start the container at creation. Ignored after creation (`ignore_changes`). Not nullable: an explicit `null` takes the default. |
| `on_boot` | `bool` | `true` | Start the container when the node boots (provider argument `start_on_boot`). Not nullable. |
| `network_firewall` | `bool` | `true` | Proxmox firewall on `eth0`. Not nullable. |
| `nesting` | `bool` | `true` | `features.nesting`. Not nullable. |
| `os_type` | `string` | `"debian"` | `operating_system.type`, passed to the provider unchanged (it validates the value). |
| `description` | `string` | `null` | Container description (Proxmox "Notes"), passed to the provider unchanged. `null` leaves the argument unset. At most 8192 UTF-8 bytes, as in `headless-vm`. |

## Outputs

| Name | Description |
|------|-------------|
| `container` | The whole `proxmox_virtual_environment_container` resource object, for parent outputs (for example the Ansible inventory: `initialization[0].hostname`, `initialization[0].ip_config[0].ipv4[0].address`) and mocked tests. It contains sensitive provider attributes, so a root module must not output it unchanged (pick attributes instead). |

## Fixed behaviour

- `unprivileged = true`; one network interface named `eth0` with one IPv4 address and gateway; one rootfs disk;
  root's SSH key only (no password).
- `lifecycle`: no `prevent_destroy`; `ignore_changes = [started, operating_system[0].template_file_id,
  initialization[0].user_account, mount_point, device_passthrough]`. A stopped/started container, a newer template
  and a new SSH key are not touched, and bind mounts or device passthrough added on the host are never removed. The
  flip side: a mount point or device somebody adds by mistake is not shown in the plan either. Use
  [`lxc-container`](/repositories/doku-tofu-modules/modules/lxc-container) unless the container's mounts and devices are really managed on the host.

## Rotating the SSH key

`bpg/proxmox` 0.112.0 marks `initialization.user_account` ForceNew for containers (Proxmox accepts
`ssh-public-keys` only at creation), so the module ignores it after creation: a new `ssh_public_key` plans no
change and never replaces the container. The key in the root is what a container created later receives. To rotate
the key of an existing container:

1. Change `ssh_public_key` in the root; its plan shows no change for the container.
2. Replace the key in the container itself, out of band: `/root/.ssh/authorized_keys`, for example with
   `pct exec <vm_id> -- …` on the node or with configuration management over the old key. Check a login with the
   new key before removing the old one.

The state keeps the key the container was created with; that is expected. A deliberate replacement, which installs
the current key in a new container (and loses the rootfs), stays possible with `tofu apply -replace=<address>`.

## Tests

```sh
tofu -chdir=modules/lxc-container-host-mounts init -backend=false -lockfile=readonly
tofu -chdir=modules/lxc-container-host-mounts test
```

The tests use `mock_provider "proxmox"` (no credentials, no network to Proxmox) and are identical in `lxc-container`
and `lxc-container-host-mounts`. `tests/profiles.tftest.hcl` plans the module through the fixture roots in
`tests/fixtures/` for a defaults-only profile and a fully overridden profile (every input, default and override),
an explicit `null` for each non-nullable bool, the `description` size limit and the key validations.
`tests/lifecycle.tftest.hcl` applies a container, shows that a later `started = false`, a different template and a
different SSH key change nothing (`ignore_changes`), and destroys it (no `prevent_destroy`). `examples/lxc-container/tests` plans the
example root.

What the tests cannot show: whether `mount_point` and `device_passthrough` are ignored. A mocked state cannot hold
either block for the module's resource in OpenTofu 1.13.9 (`override_resource` and mock defaults refuse block
fields, the module renders neither block, and a `moved` block cannot seed one from another resource). The difference
between the two modules is therefore pinned by `scripts/check-lxc-variant-drift.sh`, which requires the exact
`ignore_changes` line of each.
