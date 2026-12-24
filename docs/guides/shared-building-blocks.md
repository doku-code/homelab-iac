---
title: 'Shared building blocks: modules, the collection and the packages'
description: What homelab-iac takes from shared repositories, where it is pinned, and how to add a guest or a role the modular way
published: true
tags:
- guide
- current
editor: markdown
date: '2026-12-23T00:00:00.000Z'
dateCreated: '2026-12-10T00:00:00.000Z'
---

# Shared building blocks: modules, the collection and the packages

> **ID:** GUIDE-shared-building-blocks · **Type:** guide · **Status:** current · **Updated:** 2026-12-23 · **Source:** Homelab/homelab-iac · commit [ffdcda4fc3b7](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/ffdcda4fc3b75e7c94655b0a04b24c4a329edf3f/docs/guides/shared-building-blocks.md) · `docs/guides/shared-building-blocks.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/shared-building-blocks.md)

What more than one project can use lives in its own repository, with its own tests and releases; homelab-iac pins a
release. When a shared piece lacks something, extend it there, release it, then bump the pin here. Do not implement it
locally.

## What is shared and where it is pinned

| Shared piece | Source | Pinned in |
|---|---|---|
| Guest modules `headless-vm` (with `prevent_destroy`), `headless-vm-disposable`, `lxc-container`, `lxc-container-host-mounts` | `doku-automation/doku-tofu-modules` | each root's `source`: `?ref=` a full commit, the tag in a comment |
| Roles `doku.infra.*` | `doku-automation/doku-ansible-collection` | `ansible/requirements.yml`: release URL, `sha256`, `files_sha256`; installed by `make collections` |
| Libraries `doku-secrets`, `doku-netbox` | their SDK repositories | `requirements-doku.txt`: version and both hashes |
| Renovate presets | `doku-platform/renovate-config` | `renovate.json` `extends`, by tag (`#vX.Y.Z`) |
| Engineering toolkit `doku-engineering` | `doku-platform/doku-engineering` | not consumed yet (no package uploaded) |
| Plane client `doku-plane` | `doku-automation/doku-plane-sdk` (archived) | not consumed: retired with Plane (TASK-126) |
| Clients inside this repository (HTTP, Proxmox reads, state files) | `scripts/` | one copy each (`tests/shared-clients.py`) |

Renovate lists these pins in its [coverage inventory](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/renovate/README.md). It proposes the module pins
(one branch for every root, #820; completed by hand, see below) and the presets; the collection and the libraries are
bumped by hand, from the release.

A released version and the version pinned here are two different facts: a repository can be tagged, or prepare a
version without tagging it, well ahead of this repository's pin. The [program registry](/docs/architecture/dokulab-program#registry)
states both for each repository.

## Add a guest

1. A new OpenTofu root under `terraform/stacks/`. Call a module; write no VM or container resource. A guest that holds
   state goes on `headless-vm` (`prevent_destroy`), one that is rebuilt from code on `headless-vm-disposable`.

   ```hcl
   module "vm" {
     source = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm?ref=<40 hex>" # vX.Y.Z
   }
   ```

   Take the commit and the inputs from an existing root and from the module's own README.
2. Add the root to the module consumers' rule in `renovate.json` and to the module's row in
   `services/renovate/coverage.yaml`, then run `make docs-maps`. The module pins the Proxmox provider, so the root's
   provider moves with the module.
3. Continue with [adding a service](/docs/guides/adding-a-service): NetBox, DNS, monitoring and the rest.

A guest the modules cannot express (an appliance, an installer from an ISO) is first a request to extend the module.
If it stays a resource, it is an entry in `INLINE_VM_ROOTS` or `INLINE_CONTAINER_ROOTS` with its reason and work package
(`tests/collection-adoption.py`).

## Add a role

- Specific to one service of this homelab: a role under `ansible/roles/`.
- Useful beyond it: add it to `doku.infra` (a work package in that project), release, bump the pin, and call it as
  `doku.infra.<role>`. Addresses, names and secrets stay here, in `ansible/vars/` and the secret store.
- A role the collection owns is never copied back or called by its bare name.

## Bump a pin

Before a bump, compare the registry row with the repository's newest tag and changelog: the registry can lag behind a
release, and a prepared but untagged version is not a release.

- Modules: change the commit and the tag comment in each root (every root on one release), enter the tag and its commit
  in `MODULE_RELEASES` of `tests/collection-adoption.py`, run the tests, and prove an unchanged plan before apply.
- Collection: the new URL, version and both digests in `ansible/requirements.yml`, the `dep` in `coverage.yaml`, then
  `make collections` and `tests/collection-adoption.py`.
- Libraries: the steps at the top of `requirements-doku.txt`.

## What validation refuses

`tests/collection-adoption.py` fails for: a VM or container resource in a root or local module that is not a listed
exception; a listed exception that is gone; a module reference that is neither a local path nor `doku-tofu-modules` at
a full commit; a role of the collection in the repository or called unqualified; a `doku_*` module, or a definition of a
name the repository imports from one; and a shared pin the coverage inventory does not name.
