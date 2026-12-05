---
title: Changelog
description: ''
published: true
tags: []
editor: markdown
---

# Changelog

> **Source:** doku-automation/doku-tofu-modules · commit [a13b0a54412c](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/commit/a13b0a54412c07e89b2116868f01f3630098ffab/CHANGELOG.md) · `CHANGELOG.md` · [on v1.0.0](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/tag/v1.0.0/CHANGELOG.md)

All notable changes to this repository are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [SemVer](https://semver.org/)
as described in the README.

## [Unreleased]

### Planned

- 2.0.0 will replace the exact `bpg/proxmox` pin (`0.112.0`, kept in 1.0.0 for a byte-identical move) with a
  version range in both modules, so consumers can upgrade the provider without a module release. It is a major
  release because it changes the provider constraint consumers resolve against.

## [1.0.0] - 2026-12-04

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
