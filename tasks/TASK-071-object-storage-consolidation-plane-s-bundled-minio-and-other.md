---
id: TASK-071
title: 'Object-storage consolidation: Plane''s bundled MinIO and other S3 consumers move to Garage'
summary: 'Per consumer: compatibility, backup, bucket and key, migration, integrity check, configuration, functional check, rollback; old storage retired only after verification.'
type: task
status: cancelled
superseded_by: [TASK-098]
priority: medium
milestone: M023
created: 2026-12-04
updated: 2026-12-07
tags:
- program
depends_on:
- TASK-068
- TASK-069
related:
- ARCH-dokulab-program
- ADR-021
- ADR-012
related_decisions: []
related_implementations: []
related_tests:
- tests/plane-objects.py
- tests/plane.py
- tests/garage.py
tests_justification: ''
verification_commands: []
evidence:
- '2026-12-05 two review rounds (review-071: merge now; ten findings and ten follow-ups done); pre-merge, read-only: the live StatefulSet plane-minio-wl reads plane-doc-store exactly as the patch pins, no Secret plane-minio exists in namespace plane, MinIO pod 31 h old with 0 restarts; merged with both CronJobs suspended: nothing live changes until the switch commit (worker/task-071-switch 04d3beb487, not merged)'
- '2026-12-05 live steps 2 to 5 and 8b: bucket plane-uploads and its three keys created (Garage matches services/garage/buckets.yaml), Secrets plane-garage-store and plane-objects-mirror applied with no Plane pod restarted; CORS set and read back (preflight from the Plane origin 200, from a foreign origin HTTP 403); the mirror alert test Job failed on the empty source as intended and PlaneObjectsMirrorFailed reached the discord receiver at 14:39Z (test Job deleted); the bundled MinIO bucket holds 0 objects (Plane has no attachment yet), so copy and verify have nothing to do; from the api pod the Garage endpoint answers (403 unsigned); Plane sends no Content-Security-Policy'
- 2026-12-05 the switch (doc_store_existingSecret plane-garage-store, mirror and verify CronJobs released) merged with the guide corrections (the foreign-origin preflight answers 403; what to do when the source store is empty)
- '2026-12-05 reassessed after the operator decided to replace Plane with OpenProject (M025): the switch of Plane to Garage (04d3beb48) was taken out of the merge candidate before it reached main (Plane files equal main: bundled object store, mirror and verify suspended). Done and kept: the bucket plane-uploads with its three keys and CORS rule, the copy of the objects in it (an additional copy, used as part of the pre-migration backup, TASK-093), the mirror alert shown firing. Not to be done: steps 9 to 12 (rollout, catch-up, functional upload) and the retirement of MinIO as a separate migration: the attachments go from Plane to OpenProject bucket directly (TASK-095), and MinIO is retired with Plane (TASK-098, operator approval for any deletion). The port-forward to MinIO was stopped at 18:53Z.'
- '2026-12-05: the human interfaces of Garage (native administration interface, S3 object browser with read-only keys on backup buckets) are TASK-101, shared between M026 and this storage workstream2026-12-05 20:12Z: main (7c16319d0) carries the Garage consumers code with Plane left on its bundled store (the switch was reverted before the gate, as the operator directed for Plane-only operations)'
- '2026-12-07: superseded by TASK-098 (records pass, TASK-114). Delivered and kept: the bucket plane-uploads with its three keys and CORS rule, the copy of the objects in it, the mirror alert shown firing (2026-12-05 lines above). Stops here: Plane''s switch to Garage and steps 9 to 12 (taken out before main); the attachments go from Plane''s store straight into OpenProject''s bucket (TASK-095) and MinIO is retired with Plane (TASK-098, operator approval for any deletion).'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - Superseded in its remaining steps by M025 (TASK-095, TASK-098); kept open until the attachments are in OpenProject.
  authorization: granted 2026-12-04 for migration with rollback; deleting the old storage needs the operator's word
  workstream: Infrastructure
---

# Object-storage consolidation: Plane's bundled MinIO and other S3 consumers move to Garage

## Goal

Applications use the central S3 service instead of bundled object stores.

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

- [ ] Plane attachments on Garage (if the installed version supports an external endpoint), objects counted and checksummed, uploads and downloads checked in Plane
- [ ] every other S3 consumer found by the audit assessed, with a migration or a recorded exception
- [ ] old object stores kept until verified; their removal recorded with the operator's word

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
