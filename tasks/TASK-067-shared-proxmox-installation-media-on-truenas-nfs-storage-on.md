---
id: TASK-067
title: 'Shared Proxmox installation media on TrueNAS NFS: storage on every node, audit and consolidation, consumers'
summary: One NFS dataset on backup-pool holds ISOs, templates, import images and snippets for every Proxmox node; existing copies audited and consolidated; provisioning consumes it.
type: task
status: in-progress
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
related_tests: []
tests_justification: ''
verification_commands: []
evidence:
- 2026-12-05 worker branch imported (5 commits), merged as cand/067 with main, verification passed after adding the new root to the Renovate rules (tests/renovate.py); not yet reviewed, not live
- 2026-12-05 part 1 merged to main through the merge gate (storage definition, grants, consumers prepared); the storage is not registered yet
- '2026-12-05 live, part 1 (lead): read-only pre-checks passed (make pve-media-check on main: 2, 10 and 8 passed, both ''all checks passed''; truenas-storage-plan: backup-pool/media and its NFS share ''no change''; the export visible from all five nodes; no storage named media and no /mnt/pve/media anywhere; cluster quorate 5 of 5; the printed command identical to the reviewed one)'
- '2026-12-05 13:59 UTC: the one-time ''pvesm add nfs media ...'' as root on pve-management, exit 0; storage.cfg read back as declared; on all five nodes ''media nfs active'' with the 100 GiB quota as total, the NFS source with vers=4.2,hard,timeo=600,retrans=2 and the three directories'
- '2026-12-05 before any grant: tofu@pve has one token (mgmt, privilege separation on), no right on /storage/media, no ACL of that user on / or /storage; 14:00:21 UTC steady grant (role MediaDownload: Datastore.Audit, Datastore.AllocateTemplate on /storage/media, user and token)'
- '2026-12-05 14:00:46 to 14:01:02 UTC temporary grant PVEDatastoreAdmin on /storage/media: pve-media-storage-import ''Import successful!'', pve-media-storage-plan ''No changes. Your infrastructure matches the configuration.'' and ''plan policy: ok''; grant removed, permissions afterwards Datastore.AllocateTemplate and Datastore.Audit only (no Datastore.Allocate); nothing else ran with the token in the window'
- '2026-12-05 pve-media: plan ''2 to add, 0 to change, 0 to destroy'', ''plan policy: ok''; apply of that saved plan ''Apply complete! Resources: 2 added, 0 changed, 0 destroyed.'' (the cloud image in 2 min 56 s, the container template in 12 min 39 s from a slow mirror); pvesm list media on pve-management and pve-lab shows both volumes with the same sizes'
- '2026-12-05 media-audit with checksums (saved privately): five nodes active, ''Definition (media-storage.json): matches'', ''Summary: 23 to copy, 4 duplicated, 0 in conflict, 26 local unreferenced, 2 on media unreferenced.'', ''Nothing was copied, moved or deleted.'''
- '2026-12-05 part 2 live: step 14 offline checks of both consumer roots pass; step 15 home-assistant-image placed media:import/haos_ova-18.4.qcow2 (checksum verified by the script); step 16 home-assistant plan: No changes; step 17: a disposable VM was created twice on pve-lab from the Debian image on media (apply 39 s each, disk on local NVMe storage as planned) and removed cleanly; the run stopped at the cloud-init gate for a reason unrelated to media (TASK-083), so the full up to verification is still to repeat'
- '2026-12-07: records pass (TASK-114): stage consumer-integration → operational-verification: the code is merged and the storage is live (2026-12-05 lines); a disposable VM came up from media on 2026-12-07 (TASK-058, 2026-12-07 line), its down is still to be run; worker fields cleared (stopped, merged)'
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
  - 'live: one complete disposable VM up and down from media after the TASK-083 fix; regenerate the root-plan fixture if the live plan differs'
  - 'operator: a go per file before any node-local copy is removed (step 18)'
  authorization: 'granted 2026-12-04: the operator''s P0 storage directive; removing a node-local copy needs it verified unused'
  workstream: Infrastructure
---

# Shared Proxmox installation media on TrueNAS NFS: storage on every node, audit and consolidation, consumers

## Goal

Installation media lives once, on shared storage, and every provisioning path uses it.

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

- [ ] NFS export of the media dataset restricted to the Proxmox hosts; storage `media` (or the chosen name) with the content types the installed Proxmox supports, on every node
- [ ] audit of node-local media with checksums and guest references; consolidation procedure; removal only of verified unused copies
- [ ] OpenTofu modules, image acquisition, the disposable-VM workflow and SDK consumers use the shared storage, with download locking and checksum reuse; no silent fallback to node-local storage
- [ ] tests for the consumers' storage selection and the fallback refusal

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
