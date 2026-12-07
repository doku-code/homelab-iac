---
id: TASK-068
title: 'Garage on TrueNAS: s3.doku-lab.net, scoped buckets and keys, compatibility and negative-access tests'
summary: Garage from the TrueNAS catalog as code, data and metadata on backup-pool datasets, TLS endpoint s3.doku-lab.net, one bucket and key per consumer, proven by S3 and negative-access tests.
type: task
status: completed
priority: high
milestone: M023
created: 2026-12-04
updated: 2026-12-07
tags:
- program
depends_on:
- TASK-065
related:
- ARCH-dokulab-program
- ADR-021
- ADR-012
related_decisions: []
related_implementations: []
related_tests:
- tests/garage.py
- tests/truenas.py
- tests/truenas-storage.py
tests_justification: ''
verification_commands:
- .venv/bin/python tests/garage.py
- .venv/bin/python tests/truenas.py
- scripts/secrets.py run /garage-selftest -- make garage-selftest
evidence:
- '2026-12-05 merged to main (8635b6fd8) after two independent reviews; findings fixed: dataset ownership before the install, AccessDenied-only refusals, install scope, LAN exposure documented, plan hides a value at a secret parent path'
- '2026-12-05 live: dataset owners set (backup-pool/garage/data and meta: 0:0 0755 -> 568:568 0750, plan then no change); secrets generated into Phase /garage without printing; make truenas-apply TRUENAS_APPS=garage TRUENAS_APPS_INSTALL=garage: garage installed, plan after: no change; app RUNNING v2.6.0_1.3.0, ports 30188 and 30190 bound to 192.168.0.13'
- '2026-12-05 live: edge route s3.doku-lab.net applied on both edge proxies (failed=0), DNS answers 192.168.0.21 on dns-01 and dns-02, anonymous request through the edge answers 403'
- '2026-12-05 live: first plan failed with HTTP 500 Layout not ready on ListBuckets; fixed (no table read before the first layout, f-commit on main, fake made faithful); then make garage-buckets-apply: layout version 1 applied, keys garage-selftest-a and -b created with secrets written to /garage-selftest, two buckets, grants; after apply: Garage matches services/garage/buckets.yaml; /health 200'
- '2026-12-05 live: make garage-selftest: 14 of 14 checks passed against https://s3.doku-lab.net (upload with Content-MD5, download SHA-256, list, multipart 2 parts 6291456 bytes, delete, each key refused on the other bucket with 403 AccessDenied, ListBuckets shows only its own)'
- '2026-12-05 live: observability-agents on infra-observability-01 (metrics token file, scrape) and observability-configure (alert group garage) applied; VictoriaMetrics: up{job=garage}=1, cluster_healthy=1, no Garage alert firing; make netbox-plan: 0 to create, 0 to update'
- '2026-12-05 health probe confirmed: probe_success{job=integrations/blackbox/garage} = 1 on http://192.168.0.13:30190/health (200 only with a write quorum), covered by the alert ServiceNotAnswering; the earlier not-found was a wrong label in the lead''s query. Not verified: metadata snapshot restore is not exercised; no scheduled end-to-end S3 check yet (the self-test runs on demand); one node, one copy on the USB disk: not resilient (guide)'
- '2026-12-07: records pass (TASK-114): criteria 1 to 4 checked on the 2026-12-05 lines (install and plan without change; edge route and DNS; secrets in Phase and keys by code; self-test 14 of 14); criterion 5 partly, its reason on its line'
program:
  repo: homelab-iac
  stage: done
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: passed
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-04: the operator''s P0 storage directive (Garage deployment)'
  workstream: Infrastructure
---

# Garage on TrueNAS: s3.doku-lab.net, scoped buckets and keys, compatibility and negative-access tests

## Goal

DokuLab has one S3 service, with credentials scoped per consumer.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).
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

- [x] Garage installed from the community catalog through code (`services/truenas/apps/garage.yaml` plus installation support in the tooling), single node, replication factor 1, data and metadata datasets
- [x] s3.doku-lab.net through the edge pair with TLS; path-style and virtual-host addressing as supported — path style only; virtual-host style is not enabled (docs/guides/garage.md)
- [x] admin token in Phase, never given to consumers; bucket and key per consumer, created by code
- [x] tests: upload, download, list, delete, multipart, integrity, and refusal on an unrelated bucket
- [ ] Homepage card, NetBox, monitoring, catalog entry, backup of metadata, runbook — partly: NetBox, monitoring and the health probe in the 2026-12-05 lines, the card in services/homepage/config/services.yaml, the catalog entry in docs/architecture/data-services.md, the runbook docs/guides/garage.md; not exercised: the metadata snapshot restore (2026-12-05 line)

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

Garage v2.6.0 runs as the TrueNAS catalog app described in `services/truenas/apps/garage.yaml`, data and metadata on
`backup-pool/garage/{data,meta}` (owner 568:568), S3 at `https://s3.doku-lab.net` through the edge pair (LAN only),
admin API on 192.168.0.13:30190 only. Layout, buckets, keys and grants come from `services/garage/buckets.yaml`
(`make garage-buckets-plan|apply`); each consumer gets its own bucket and key, the admin token stays in `/garage`.
The self-test passed 14 of 14 live, including the refusals between the two test keys. Scrape and the alert group
`garage` are live. One node, one copy on the USB disk: not resilient; consumers are onboarded by TASK-070 and
TASK-071. Procedure and recovery: [Garage guide](../docs/guides/garage.md).
