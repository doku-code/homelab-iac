---
title: 'TASK-079 — CI runtime images and caching: prebuilt, digest-pinned tools instead of per-run installation'
description: Versioned CI runtime images with the controller Python, OpenTofu, Terraform, Ansible, gitleaks and the validation dependencies, built reproducibly and scanned, consumed by digest; dependency caches where Forgejo supports them.
published: true
tags:
- task
- planned
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-079 — CI runtime images and caching: prebuilt, digest-pinned tools instead of per-run installation

> **ID:** TASK-079 · **Type:** task · **Status:** planned · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [2d98eb62e939](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2d98eb62e9396f6ccd7959bc3974bd33fe2d29e7/tasks/TASK-079-ci-runtime-images-and-caching-prebuilt-digest-pinned-tools-i.md) · `tasks/TASK-079-ci-runtime-images-and-caching-prebuilt-digest-pinned-tools-i.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-079-ci-runtime-images-and-caching-prebuilt-digest-pinned-tools-i.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [TASK-077 — CI baseline and execution architecture: runner topology, measured bottlenecks, pool and trust-boundary decision](/tasks/task-077-ci-baseline-and-execution-architecture-runner-topology-measu)

## Goal

A Validate run no longer downloads and installs its toolchain.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).
- Discovery 2026-12-04 (read-only): TrueNAS 25.10.7 (Intel N100, 15.4 GiB, VMs supported, 11.7 GB free for VMs), API over
  WebSocket JSON-RPC (`services/observability/truenas-exporter.py`, key in `/truenas`). Destination: the existing, empty
  pool `backup-pool` on a 1 TB USB Seagate Backup Plus Slim (899 GiB available), confirmed by the operator; a temporary
  single-disk location until a real backup disk is added, explicitly not resilient. SSD pool `apps-pool` (133 GiB free)
  holds an empty leftover `apps-pool/pbs_os`. The Garage app is in the TrueNAS community catalog (app 1.3.0, Garage
  v2.6.0). Proxmox: 30 guests, 1.5 TiB provisioned (788 GiB of it four stopped Windows VMs), no shared storage yet.
- Allocation on `backup-pool`: PBS datastore zvol 500 GiB (fully reserved); installation media dataset quota 100 GiB;
  Garage data quota 120 GiB and metadata quota 10 GiB; about 170 GiB (19 %) kept free. PBS system disk: a 32 GiB zvol on
  `apps-pool`. Retention: keep-last 3, daily 7, weekly 4, monthly 3.

## Acceptance criteria

- [ ] what each workflow installs per run, with its cost, listed from real logs
- [ ] image or images (common base plus specialised where smaller is better) with pinned, checksum-verified upstream artefacts, immutable tags, digest-pinned consumers, Renovate updates, vulnerability and secret scan
- [ ] part of the doku-automation runtime initiative, not a parallel project
- [ ] caches keyed by lock files and tool versions for pip, OpenTofu providers and Ansible collections where the deployed Forgejo and runner support them; nothing a pull request writes is read by a trusted job; no credential or state cached
- [ ] Validate's setup time before and after, from real runs

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

_Not completed._
