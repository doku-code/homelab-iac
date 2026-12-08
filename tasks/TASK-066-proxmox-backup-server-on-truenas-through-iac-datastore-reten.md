---
id: TASK-066
title: 'Proxmox Backup Server on TrueNAS through IaC: datastore, retention, verification, Proxmox registration, restore test'
summary: A PBS VM on TrueNAS from code, its datastore on a backup-pool zvol, schedules and retention for every recovery-critical guest, registered on the cluster, proven by a real restore.
type: task
status: in-progress
priority: critical
milestone: M023
created: 2026-12-04
updated: 2026-12-08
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
- 2026-12-05 round-1 fixes imported (head 829d1117), merged as cand/066, verification passed after a .gitleaksignore entry for a Make macro call
- '2026-12-05 round 2 imported (head effd3891): identities per namespace, client-side encryption with jobs held until three key copies are verified, read-only plan, capacity estimate (not validated: 44 GiB to 1633 GiB with retention until live per-VM usage is read), alerts through the Loki ruler, no Alertmanager port; lead added /pbs to the bootstrap paths; sandbox verification passed'
- 2026-12-05 reviewed implementation merged to main through the merge gate (root, role, client-side encryption keys with recovery checks, capacity check, declarative jobs, alerts); nothing deployed yet
- '2026-12-05 capacity follow-up reviewed in two rounds (review-066cap, opus, high effort; final verdict merge): default retention 3/7/3/1 (lead decision: at equal modelled size and history, the fewest daily-spaced snapshots; 14 snapshots, 61 days, 398.9 GiB modelled of 500), the k3s servers in namespace doku-lab/k3s with their own storage and weekly job, pbs-capacity.py with pruning and per-job measurement, tests/pbs.py as a Validate step, the weekly-series guard alert, forget probes built from the declaration, duplicate namespace and prune-id refusals'
- '2026-12-05 deployment steps 1 and 2: SSO client secret generated and the Authentik application pbs deployed; official ISO checksum as pinned, prepared ISO built and placed on the media dataset through a Proxmox node mount (the workstation has no SSH access to TrueNAS), read back with the same checksum'
- '2026-12-05 step 3 against TrueNAS 25.10.7 found four defects in scripts/truenas-vms.py: vm.create failed once on libvirt not started, then timed out client-side after 30 s while the VM was created; the display device needs a password on this version; the OS disk serial was never sent, so TrueNAS generated one and the answer file disk filter would find no disk. The VM exists STOPPED with disk, CD and NIC and was never started; fixes with the worker'
- '2026-12-05 TrueNAS VM tool after the first live run, three review rounds by review-066tn (opus, high): round 1 merge after four majors (display password length for SPICE, start must refuse while the plan has changes, tests/truenas-vms.py into Validate, the prepared ISO''s mode on a second copy), round 2 merge after one minor (exit codes), round 3 merge. Result (branch task/task-066-capacity, head 019d98190): the display password is 32 hexadecimal characters under /truenas (make truenas-vms-secrets), compared by equality only and reported as not comparable when TrueNAS does not return it; the server''s text is never printed for a display device; start runs the comparison and refuses while changes, manual lines or an extra DISK or RAW device exist; exit codes 0 nothing, 2 changes, 3 not ready, 1 error; a reconnect after every timeout, opened before the old session is closed; the serial set through vm.device.update on a stopped VM with a read-back; a committed public-schema fixture (tests/fixtures/truenas-api/)
  so the two schema checks no longer skip; a Validate step make truenas-vms-check. Capacity review (review-066cap, opus): merge. On the candidate: tests truenas-vms, pbs, truenas, truenas-storage exit 0 with no SKIPPED.'
- 'Live items still to read (guide''s checklist): whether vm.query returns the display password, whether vm.device.update keeps the serial and accepts the echoed zvol keys, the SPICE limit, the prepared ISO''s mode (600, owner 0 when last read) and the VM process''s user, the display not listening on the LAN, vmalert keeping the eight-day timer across a restart.'
- '2026-12-05 20:12Z: capacity, retention and the TrueNAS VM tool fixes merged to main in 7c16319d0 through the gate (review round 3: merge); the live steps (secrets, plan, apply, installer) follow'
- '2026-12-05 first live apply for the VM as the first run left it: TrueNAS 25.10.7 refused the serial change (vm.device.update: attributes.serial is read-only), nothing changed. Decision: a serial is fixed at creation and recorded in the VM file (system disk: the generated LvZQ5aZp), the ISO filter and the role''s datastore path derive from the file; the tool never updates a serial and still never deletes a device. Delivered by the worker (worker/task-066-disk-serial 721947915, four commits; tests truenas-vms, pbs, truenas-storage pass on the workstation); independent review (opus, high) running.'
- '2026-12-05 independent review (opus, high) of the disk-serial change: no blocker or major, no path that installs on or formats the wrong disk; ten items fixed by the worker (a serial must be a quoted string, unique per disk and never ending in -part<N>; the not-comparable display password line; the ISO check before the start; one size parser; the role''s values and refusals evaluated through ansible-playbook in the test): worker/task-066-disk-serial e0ba18e81, tests truenas-vms, pbs, truenas-storage, truenas pass on the workstation.'
- '2026-12-07: records pass (TASK-114): the first blocker reworded: the truenas-vms.py fixes are on main (7c16319d0, 6d2b36a5..b43824d0), the live steps remain; worker fields cleared (branches merged)'
- '2026-12-08 01:05Z-01:55Z (lead), LIVE, checklist steps 2 to 5 (outputs .local/reviews/pbs/): the card''s ''being installed'' was the true state (VM id 2 STOPPED, pbs.doku-lab.net 502). Step 2 repeated: the prepared installer of 2026-12-05, local and on the NAS, still selected the serial ''PBS-OS'' that no disk has (why the first run installed nothing); rebuilt (filter.ID_SERIAL = LvZQ5aZp), the old file removed on the node, the new one copied, ''600 0'', the same checksum on both sides. NAS pools all ONLINE and healthy, no scan or job running. Step 3: plan exactly as the guide gives it for the first run''s VM; ''pbs: attached DISPLAY''; the plan afterwards shows no line for the display''s password (compared and equal); ''pbs: started'' 01:48:29Z; STOPPED again by 01:50:53Z (the unattended installation took under two and a half minutes on fast-pool, not ten); the system zvol then held 1.93 GiB. Step 4: the official ISO back under the same name, 0644, same size (its checksum on the node was still being read when this was written: reads from backup-pool/media over the node''s NFS mount ran at about 1.3 MiB/s, cause not looked for); local prepared ISO and answer file removed. Step 5: ''pbs: attached DISK /dev/zvol/backup-pool/pbs-datastore'', then the guide''s exit 1: TrueNAS stored the serial pt2uzfEL, not the PBS-DATASTORE sent: recorded in the VM file (b5789fd5) with autostart true (0cf10bda); from that tree (the same tool as main''s): ''autostart: False -> True'', ''pbs: updated autostart'', empty plan, ''pbs: started'' 01:53:57Z. Port 8007 answered 28 s later: https://192.168.0.15:8007 → 200, https://pbs.doku-lab.net → 200 through the edge; the API refuses an unauthenticated version read (''authentication failed''). NOT done: step 6 (the host key is not pinned: its ED25519 fingerprint as ssh-keyscan returns it is SHA256:6OvFZM1PUU+3PJpiajvFLYofwgv2TjO9U7ilhJGBqh0 and has to be compared with the one on the VM''s login screen in TrueNAS, the operator''s comparison), step 7 onward (configuration, encryption keys with the operator, the cluster''s storages and jobs, restore test). PBSDown keeps firing until the exporter has its token (step 9).'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: passed
  artifacts: []
  blockers:
  - 'live steps 3 to 5 from main (the truenas-vms.py fixes this blocker waited for are merged: 7c16319d0, 6d2b36a5..b43824d0); the round 2 items before step 9 as the 2026-12-05 lines record them'
  - 'step 6 needs the VM display (operator, or another supported way); step 8 needs the operator (passphrase, paper); delete the PBSDown silence at step 9 (set 2026-12-05 for 14 days, alertname PBSDown only)'
  - 'operator: confirm a copy of the age identity, the recovery bundle and its companion file exists outside the homelab and TrueNAS, else backup jobs stay gated on the paper check'
  authorization: 'granted 2026-12-04: the operator''s P0 storage directive (PBS deployment); a restore only into a disposable guest'
  workstream: Security and Recovery
---

# Proxmox Backup Server on TrueNAS through IaC: datastore, retention, verification, Proxmox registration, restore test

## Goal

Backups of the Proxmox guests exist again, on a PBS that can be rebuilt from the repository, and a restore has been shown to work.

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

- [ ] PBS VM on TrueNAS from code (system disk on apps-pool, datastore on the backup-pool zvol, ext4 or xfs inside), unattended installation where supported, version recorded
- [ ] DNS name, TLS with a verified fingerprint, Phase-managed credentials (`/pbs`), a scoped backup identity per client, API tokens not root
- [ ] datastore with prune (keep-last 3, daily 7, weekly 4, monthly 3), garbage collection and verify jobs
- [ ] PBS storage registered on the doku-lab cluster; backup jobs cover the recovery-critical and management guests (coverage table in the guide; the stopped Windows VMs excluded with the reason)
- [ ] a real restore of a disposable guest, booted and checked
- [ ] PBS configuration, credentials and the encryption key have a recovery copy outside PBS (recovery bundle)
- [ ] Homepage card, NetBox, monitoring and failure notifications, catalog entry, runbook (service integration contract)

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
