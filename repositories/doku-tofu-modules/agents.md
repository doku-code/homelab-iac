---
title: AGENTS.md
description: ''
published: true
tags: []
editor: markdown
---

# AGENTS.md

> **Source:** doku-automation/doku-tofu-modules · commit [3c6e3e7f05fc](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/commit/3c6e3e7f05fc9869c393398744fb554b0348ca38/AGENTS.md) · `AGENTS.md` · [on v1.4.0](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/tag/v1.4.0/AGENTS.md)

Instructions for coding agents (and humans) working in this repository.

## What this repository is

Reusable OpenTofu modules consumed by roots in other repositories through tagged Git sources
(`git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/<name>?ref=vX.Y.Z`).
A change here reaches real Proxmox VMs once a consumer bumps its `ref`, so behaviour stability matters more
than tidiness.

## Rules

- **Never change rendered behaviour in a minor or patch release.** Resource addresses, variable names, types,
  defaults, validations, outputs and every rendered argument are the contract. Anything that would change a
  consumer's plan is a major version (see README "Versioning"). If you find a defect, report it; fix it only
  as a deliberate, changelogged change.
- **`headless-vm` and `headless-vm-disposable` must stay identical** apart from the single
  `    prevent_destroy = true` line. Edit `modules/headless-vm` first, then copy `main.tf` (without that line),
  `variables.tf`, `outputs.tf`, `versions.tf`, `.terraform.lock.hcl` and `tests/` to the disposable module.
  `scripts/check-disposable-drift.sh` enforces this in CI.
- **`lxc-container` and `lxc-container-host-mounts` must stay identical** apart from the single `ignore_changes`
  line of the lifecycle block (the host-mounts variant adds `mount_point, device_passthrough`). Edit
  `modules/lxc-container` first, then copy `main.tf` (keeping the variant's line), `variables.tf`, `outputs.tf`,
  `versions.tf`, `.terraform.lock.hcl` and `tests/` to the variant. `scripts/check-lxc-variant-drift.sh` enforces this in CI.
- Keep the provider pin exact and identical in each module's `versions.tf`, the example and every committed
  `.terraform.lock.hcl` (all-platform hashes; CI initialises with `-lockfile=readonly`).
- Modules declare no `provider` blocks and no `required_version` (each root pins its engine).
- Tests are mocked only (`mock_provider "proxmox"`): no credentials, no network to Proxmox, no real state.
  Every new input needs a test that checks the argument it renders, for its default and for an override.
  Root-module tests go through `tests/fixtures/*` because the `vm` output carries sensitive attributes.
- Every user-visible change gets a `CHANGELOG.md` entry under `Unreleased`.
- Commits follow Conventional Commits (`feat(headless-vm): …`, `fix(…)`, `test(…)`, `docs(…)`, `ci: …`).
- Never commit `.terraform/`, state, plans, `*.tfvars` or secrets.

## Checks

```sh
sh scripts/ci-checks.sh
```

runs `tofu fmt -check -recursive`, the drift checks, `tofu init -backend=false -lockfile=readonly` + `validate`
for every directory under `modules/` and `examples/`, and `tofu test` where a `tests/` directory exists.
It needs OpenTofu 1.13.9 (`sh scripts/install-tofu.sh`).

## Layout

```
modules/<name>/            main.tf, variables.tf, outputs.tf, versions.tf, README.md, .terraform.lock.hcl, tests/
examples/<name>/           minimal root using source = "../../modules/<name>"
scripts/                   CI helpers (install, checks, drift check, release)
.forgejo/workflows/        ci.yml (PRs, main), release.yml (v* tags; release-guard.sh: SemVer tag on main
                           with a CHANGELOG section). Pin every action to a full commit SHA with a
                           `# vX.Y.Z` comment, and pass ${{ }} values to run scripts only through env.
```
