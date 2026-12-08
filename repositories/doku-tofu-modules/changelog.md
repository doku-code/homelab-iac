---
title: Changelog
description: ''
published: true
tags: []
editor: markdown
---

# Changelog

> **Source:** doku-automation/doku-tofu-modules · commit [15582e400df3](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/commit/15582e400df366af5116ab06013421ba67064988/CHANGELOG.md) · `CHANGELOG.md` · [on v1.2.0](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/tag/v1.2.0/CHANGELOG.md)

All notable changes to this repository are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [SemVer](https://semver.org/)
as described in the README.

## \[Unreleased\]

### Planned

- 2.0.0 will replace the exact `bpg/proxmox` pin (`0.112.0`, kept in 1.0.0 for a byte-identical move) with a
  version range in both modules, so consumers can upgrade the provider without a module release. It is a major
  release because it changes the provider constraint consumers resolve against.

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
