---
title: 'TASK-068 — Garage on TrueNAS: s3.doku-lab.net, scoped buckets and keys, compatibility and negative-access tests'
description: Garage from the TrueNAS catalog as code, data and metadata on backup-pool datasets, TLS endpoint s3.doku-lab.net, one bucket and key per consumer, proven by S3 and negative-access tests.
published: true
tags:
- task
- in-progress
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-068 — Garage on TrueNAS: s3.doku-lab.net, scoped buckets and keys, compatibility and negative-access tests

> **ID:** TASK-068 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-068-garage-on-truenas-s3-doku-lab-net-scoped-buckets-and-keys-co.md)

## Goal

DokuLab has one S3 service, with credentials scoped per consumer.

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

- [ ] Garage installed from the community catalog through code (`services/truenas/apps/garage.yaml` plus installation support in the tooling), single node, replication factor 1, data and metadata datasets
- [ ] s3.doku-lab.net through the edge pair with TLS; path-style and virtual-host addressing as supported
- [ ] admin token in Phase, never given to consumers; bucket and key per consumer, created by code
- [ ] tests: upload, download, list, delete, multipart, integrity, and refusal on an unrelated bucket
- [ ] Homepage card, NetBox, monitoring, catalog entry, backup of metadata, runbook

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
```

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
