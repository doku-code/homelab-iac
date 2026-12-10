---
title: Changelog
description: ''
published: true
tags: []
editor: markdown
---

# Changelog

> **Source:** doku-automation/doku-ansible-collection · commit [564e51068237](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/commit/564e5106823730ea4cbc12ceb0dc5ca0fc299b05/CHANGELOG.md) · `CHANGELOG.md` · [on v0.2.0](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/tag/v0.2.0/CHANGELOG.md)

All notable changes to the `doku.infra` collection. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/).
A release is the Git tag `v<version>` on `main` (see README, "Release").

## \[Unreleased\]

## \[0.2.0\]

The behaviour of the 0.1.0 roles is unchanged.

### Added

- Role `doku.infra.internal_resolvers`: internal DNS servers as the only resolvers of a static systemd-networkd link
  (from homelab-iac). No default servers; the refused inventory groups and the drop-in's header comment are variables.
- Role `doku.infra.forgejo_runner`: Forgejo Actions runner processes on rootful Podman (from homelab-iac), with
  runner 13.0.0 and its checksum. No default instances and no default registry host; the token variables are
  declared `no_log`. Unlike homelab-iac's role, the registry login check also requires
  `forgejo_runner_registry_url`.
- A `README.md` for every role with its variables and an example.
- Tests: homelab-iac adoption renders compared byte for byte, input refusals of the new roles, and that the runner's
  secrets are not printed at `-vvv` by the argument validation (passing or failing) or by the tasks up to the first
  host check. The later `no_log` tasks are homelab-iac's, held by comparing the tasks' structure.

## \[0.1.0\]

### Added

- Role `doku.infra.headless_baseline`: apt refresh, package list, host name and enabled services for a headless
  Debian guest.
- Role `doku.infra.guest_base`: Linux and Windows guest baseline (packages, guest agent, host name).
- Role `doku.infra.nfs_server`: NFSv4-only export of one dedicated data disk to a client list, with an
  nftables allow-list. Refuses an empty client list and catch-all entries before changing anything; the
  header comments of the rendered files are variables, so a consumer can keep its files byte-identical.
- `meta/argument_specs.yml` for every role; no site-specific defaults (enforced by `tests/policy`).
- Behaviour tests on localhost only: template renders compared byte for byte with homelab-iac's, and input
  checks that stop the role before it changes anything.
- CI (`ansible-lint` production profile, `ansible-test sanity`, syntax-check, pytest) with hash-locked Python
  dependencies, and a tag-driven release workflow (read-only verify job, separate release job holding the
  write token) that attaches the built collection tarball to a Forgejo release.

### Fixed

- Release workflow: hand the tarball from the verify job to the release job with the Forgejo fork's patch
  commits of the artifact actions: `forgejo/upload-artifact@16871d9e` ("v4.3.1: disable GHES check") and
  `forgejo/download-artifact@d8d0a990` ("v4.1.4: disable GHES check"), both 2024-03-21 and reachable only from
  the fork's floating `v4` tags. The upstream `actions/upload-artifact` / `actions/download-artifact` v4
  (`@actions/artifact` v2+) stop with `GHESNotSupportedError` on Forgejo, and so do the fork's `v4.3.1` /
  `v4.1.4` release tags, which are plain upstream mirrors. The first two `v0.1.0` runs failed there, before
  any release was created.
