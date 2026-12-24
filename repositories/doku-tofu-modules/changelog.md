---
title: Changelog
description: ''
published: true
tags: []
editor: markdown
---

# Changelog

> **Source:** doku-automation/doku-tofu-modules · commit [6951f412beaf](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/commit/6951f412beafdf0c1349eb0ced53c280383284d4/CHANGELOG.md) · `CHANGELOG.md` · [on v1.6.0](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/tag/v1.6.0/CHANGELOG.md)

All notable changes to this repository are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [SemVer](https://semver.org/)
as described in the README.

## \[Unreleased\]

### Planned

- 2.0.0 will replace the exact `bpg/proxmox` pin (`0.112.0`, kept in 1.0.0 for a byte-identical move) with a
  version range in both modules, so consumers can upgrade the provider without a module release. It is a major
  release because it changes the provider constraint consumers resolve against.

## \[1.6.0\] - 2026-12-23

### Fixed

- `modules/lxc-container` and `modules/lxc-container-host-mounts` ignore `initialization[0].user_account` after
  creation (`lifecycle.ignore_changes`). `bpg/proxmox` 0.112.0 marks it ForceNew for containers, so a changed
  `ssh_public_key` (a rotated key file) planned the replacement of the container, rootfs included. It now plans no
  change; an unchanged key plans what v1.3.0 planned, so an upgrade plans no change. Rotating the key of an existing
  container becomes an out-of-band step (module README, "Rotating the SSH key"). The stale comment "no live
  container uses it" is corrected; the modules still set no `prevent_destroy`.

### Changed

- Module READMEs state the engine minimum: `modules/headless-vm` needs OpenTofu `>= 1.9.0` since v1.5.0 (its `bios`
  validation references `var.efi_disk`; 1.8.0 rejects that, 1.9.0 validates). The container modules have no such
  validation. Documentation only: the modules still set no `required_version`.
- `renovate.json` extends the shared preset at `local>doku-platform/renovate-config#v1.2.0` instead of its default
  branch. Tooling only: no module, example or rendered behaviour changes.
- `.forgejo/workflows/ci.yml` and `release.yml` set `permissions: {}` at the top and `contents: read` on the `checks`
  jobs (the `release` job keeps `contents: write`), so no job runs with the default token scope. Tooling only.

## \[1.5.0\] - 2026-12-11

### Added

- Passthrough inputs in `modules/headless-vm` and `modules/headless-vm-disposable`: `bios` (`"seabios"` default or
  `"ovmf"`, which requires `efi_disk`), `efi_disk` (`{ datastore_id, pre_enrolled_keys = false }`, rendered with
  `file_format = "raw"` and `type = "4m"`, default `null`), `vga_type` (default `null`), `hostpci` (list of
  `{ mapping, device = hostpci<index>, pcie = false, rombar = true, rom_file, xvga = false }`, by resource mapping
  only, default `[]`), `usb` (list of `{ mapping, usb3 = false }`, by mapping only, at most 5, default `[]`) and
  `hook_script_file_id` (default `null`). They let a guest own a GPU and input devices, as the kiosk root of
  `homelab-iac` needs. The defaults render what v1.4.0 rendered (`bios = "seabios"` is the provider default), so a
  v1.4.0 consumer that does not pass them plans no changes. What `bpg/proxmox` 0.112.0 does when these change on an
  existing VM (in-place update, reboot needed, `efi_disk.type` would replace the VM) is recorded in the module
  README, "Passthrough guests".

## \[1.4.0\] - 2026-12-10

### Added

- `serial_device` (`bool`, default `false`) input in `modules/headless-vm` and `modules/headless-vm-disposable`:
  `true` adds one socket serial device (`serial0`), which stops the `serial-getty@ttyS0` restart loop of Debian
  cloud-image guests and makes `qm terminal` work. The default renders no `serial_device` block, so a v1.3.0
  consumer that does not pass it plans no changes. On a running VM the change needs a stop and start, which the
  module does not do itself.

## \[1.3.0\] - 2026-12-10

### Added

- `disk_iothread` (`bool`, default `false`), `network_firewall` (`bool`, default `true`), `network_queues` (`number`,
  default `0`, 0–64) and `data_disks` (list of `{ interface = "scsi1".."scsi7", size (GB), datastore_id = optional
  (default `profile.disk_datastore`), discard = optional `"ignore"`, ssd = optional `false`, iothread = optional
  `false` }`, default `[]`) inputs in `modules/headless-vm` and `modules/headless-vm-disposable`, rendered as
  `disk[0].iothread`, `network_device.firewall` (previously fixed to `true`), `network_device.queues` and extra raw
  `disk` blocks after the OS disk (no `import_from`, so the ignored `disk[0].import_from` stays the OS disk's). The
  defaults render what v1.2.0 rendered (`iothread = false` and `queues = 0` are the bpg/proxmox 0.112.0 defaults), so
  a v1.2.0 consumer that does not pass them plans no changes; a planned-values comparison with the real provider
  confirmed this. They exist so the hand-written VM roots of `homelab-iac` can call the module with an unchanged plan:
  `disk_iothread` for the roots that set iothread on the OS disk, `network_firewall` for those with the NIC firewall
  off, `network_queues` for those with virtio queues, `data_disks` for those with a raw data disk, which a move would
  otherwise detach. `data_disks` must be listed in ascending interface order (so the disk indexes follow the
  interfaces) and a `datastore_id` must not be empty (omit it for the profile's). Mocked tests cover each default,
  overrides and the validations.
- `modules/lxc-container`: one unprivileged LXC container (`bpg/proxmox` 0.112.0) with the `headless-vm` conventions:
  `profile` (plus `swap`), `template_file_id`, `ssh_public_key`, `tags`, `started`, `on_boot`, `network_firewall`,
  `nesting` (the four booleans non-nullable), `os_type`, `description`; output `container`. It ignores `started` and
  the template after creation, so a plan shows any mount point or device added on the host; no `prevent_destroy`.
- `modules/lxc-container-host-mounts`: the same module that also ignores `mount_point` and `device_passthrough`, for
  containers whose mounts and devices are managed on the host. `scripts/check-lxc-variant-drift.sh` keeps the two
  identical apart from that line.
- `examples/lxc-container` and mocked tests for every input of both container modules.

## \[1.2.0\] - 2026-12-05

### Added

- `agent_timeout` input (`string`, default `null`) in `modules/headless-vm` and `modules/headless-vm-disposable`,
  rendered as `agent.timeout` of `proxmox_virtual_environment_vm.this`: how long `bpg/proxmox` waits for the QEMU
  guest agent to report an IP address after creating a started VM and on every refresh (on expiry it only warns).
  The default leaves the argument unset, so the provider default of 15 minutes applies and a v1.1.0 consumer that
  does not pass it plans no changes (the mocked defaults plan is byte-identical to v1.1.0's). A validation accepts
  whole hours, minutes and seconds greater than zero (`"30s"`, `"2m"`, `"1h30m"`). Roots whose image has no agent and
  whose configuration tool installs it after the apply (the disposable VM root) set it short; until then every apply
  waited the full 15 minutes. Setting it on an existing VM is an in-place update of the `agent` block without a reboot
  (the provider warns that one is required). Mocked tests cover the unset default, an explicit null, overrides,
  the rejected forms and a disposable apply/destroy with a 30 s wait.
- `docs/bpg-proxmox-agent-wait.md`: what `bpg/proxmox` 0.112.0 does with `agent.timeout` (read from the provider
  source at `v0.112.0`; unverified points listed) and the decision note for guests without an agent: (a) this input,
  recommended now; (b) the agent installed by cloud-init vendor data, the target once the shared `media` storage
  offers `snippets` (needs a further optional module input); (c) an image that ships the agent, preferable if an
  image pipeline is built anyway.

## \[1.1.0\] - 2026-12-04

### Added

- `description` input (`string`, default `null`) in `modules/headless-vm` and `modules/headless-vm-disposable`,
  passed unchanged to the `description` (Proxmox "Notes") of `proxmox_virtual_environment_vm.this`. The default
  leaves the argument unset, so a v1.0.0 consumer that does not pass it plans no changes. A validation rejects
  descriptions over 8192 UTF-8 bytes (stricter than the Proxmox VE limit of 8 KiB characters). Mocked tests cover
  the null default, a multi-line override and the size limit at 8192/8193 bytes (ASCII and multi-byte).

## \[1.0.0\] - 2026-12-04

### Added

- `modules/headless-vm`: the homelab-iac `terraform/modules/headless-vm` module, moved without behavioural change.
  The resource body, `variables.tf`, the output and the provider constraint (`bpg/proxmox` `0.112.0`, no engine
  constraint) are byte-for-byte those of homelab-iac; the only difference is the file layout (the `terraform` block
  moved to `versions.tf`, the output to `outputs.tf`). Resource address `proxmox_virtual_environment_vm.this`,
  variable names, defaults and the `vm` output are unchanged, so consumers switching from the local path plan no changes.
- `modules/headless-vm-disposable`: the same module without `lifecycle { prevent_destroy = true }`, for short-lived VMs.
- Mocked `tofu test` suites for both modules (defaults-only and fully overridden profiles, input validation, and a
  mocked apply/destroy for the disposable module).
- `examples/headless-vm`, CI and release workflows, and a drift check that keeps the two modules identical apart
  from the lifecycle guard.
