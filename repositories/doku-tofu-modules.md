---
title: doku-tofu-modules
description: ''
published: true
tags: []
editor: markdown
---

# doku-tofu-modules

> **Source:** doku-automation/doku-tofu-modules · commit [17faee8c5aa8](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/commit/17faee8c5aa8e12fcc6cc9e7255ee8b3b250a3f7/README.md) · `README.md` · [on v1.3.0](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/tag/v1.3.0/README.md)

Reusable OpenTofu modules for DokuLab (Proxmox VE via the `bpg/proxmox` provider), released as Git tags.
Roots in other repositories consume a module by tag; nothing here holds state, credentials or environment data.

| Module | Purpose |
|--------|---------|
| [`modules/headless-vm`](/repositories/doku-tofu-modules/modules/headless-vm) | One long-lived headless VM (cloud-init, static IPv4, Ed25519 key), protected by `prevent_destroy`. Moved unchanged from homelab-iac. |
| [`modules/headless-vm-disposable`](/repositories/doku-tofu-modules/modules/headless-vm-disposable) | The same VM without `prevent_destroy`, for short-lived machines. Kept identical to `headless-vm` by a CI check. |
| [`modules/lxc-container`](/repositories/doku-tofu-modules/modules/lxc-container) | One unprivileged LXC container (static IPv4 on `eth0`, Ed25519 key), the container counterpart of `headless-vm`; no `prevent_destroy`. Strict: a mount point or device added on the host shows up in the plan. |
| [`modules/lxc-container-host-mounts`](/repositories/doku-tofu-modules/modules/lxc-container-host-mounts) | The same container that also ignores `mount_point` and `device_passthrough`, for containers whose mounts and devices are managed on the host. Kept identical to `lxc-container` by a CI check. |

## Consuming a module

Reference a release tag, never a branch:

```hcl
module "runner" {
  source = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm?ref=v1.3.0"
  # inputs: see modules/headless-vm/README.md
}
```

Then run `tofu init -upgrade` (or `tofu get -update`) in the root. The root keeps pinning its engine and its own
`bpg/proxmox` version in its lock file; the module pins `bpg/proxmox` exactly (`0.112.0`), so the root's
constraint must allow that version. Switching from the former local path (`../../modules/headless-vm`) to the
`v1.0.0` tag (or any later 1.x tag) keeps the resource addresses, so the plan shows no changes.

The `.terraform.lock.hcl` files under `modules/` and `examples/` only make CI's `tofu init -lockfile=readonly`
reproducible; OpenTofu ignores a module's lock file, so they do not constrain consumers (only the root's own lock
file and the module's `required_providers` constraint do).

## Versioning

Releases are SemVer tags `vX.Y.Z` on `main`; each has a section in [CHANGELOG.md](/repositories/doku-tofu-modules/changelog) that becomes the
Forgejo release text.

- **Major**: anything that can change a consumer's plan or break its configuration: renamed or removed
  variables or outputs, changed defaults, changed rendered arguments, a different resource address,
  a narrower provider or engine constraint (including a `bpg/proxmox` pin bump).
- **Minor**: backwards-compatible additions, for example a new optional variable whose default renders
  exactly what was rendered before, or a new module.
- **Patch**: documentation, tests and CI only; no change to any `.tf` file under `modules/`.

## Development

```sh
sh scripts/ci-checks.sh   # fmt, drift check, init/validate every module and example, tofu test
```

Requires OpenTofu 1.13.9 (`sh scripts/install-tofu.sh` installs it SHA256-verified, or `mise use -g opentofu@1.13.9`).
Tests use `mock_provider "proxmox"`; they need the OpenTofu registry for the provider, but no credentials and no
Proxmox. CI runs the same script on pull requests and pushes to `main` (`.forgejo/workflows/ci.yml`); a pushed
`v*` tag re-runs it and publishes the release (`.forgejo/workflows/release.yml`).

## Releasing

1. Move the `Unreleased` entries in `CHANGELOG.md` to a new `## [X.Y.Z] - YYYY-MM-DD` section and merge to `main`.
2. Tag the merge commit `vX.Y.Z` and push the tag. `scripts/release-guard.sh` fails the release unless the tag
   matches `^v[0-9]+\.[0-9]+\.[0-9]+$`, the tagged commit is on `main` and the CHANGELOG has its section; a re-run
   for a tag that already has a release succeeds without changing it.

## License

[MIT](https://git.doku-lab.net/doku-automation/doku-tofu-modules/src/tag/v1.3.0/LICENSE)

## Documentation of this release

- [AGENTS.md](/repositories/doku-tofu-modules/agents) (`AGENTS.md`)
- [Changelog](/repositories/doku-tofu-modules/changelog) (`CHANGELOG.md`)
- [Guest agent wait in `bpg/proxmox` 0.112.0](/repositories/doku-tofu-modules/docs/bpg-proxmox-agent-wait) (`docs/bpg-proxmox-agent-wait.md`)
- [headless-vm-disposable](/repositories/doku-tofu-modules/modules/headless-vm-disposable) (`modules/headless-vm-disposable/README.md`)
- [headless-vm](/repositories/doku-tofu-modules/modules/headless-vm) (`modules/headless-vm/README.md`)
- [lxc-container-host-mounts](/repositories/doku-tofu-modules/modules/lxc-container-host-mounts) (`modules/lxc-container-host-mounts/README.md`)
- [lxc-container](/repositories/doku-tofu-modules/modules/lxc-container) (`modules/lxc-container/README.md`)
