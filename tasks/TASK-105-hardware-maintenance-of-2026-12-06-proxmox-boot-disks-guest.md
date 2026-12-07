---
id: TASK-105
title: "Hardware maintenance of 2026-12-06: Proxmox boot disks, guest storage per node, TrueNAS fast-pool and boot disk"
summary: pve-core and pve-compute boot from 256 GB NVMe disks and keep guests on core-vms and lab-vms; TrueNAS runs its apps and Garage from fast-pool and boots from the Intel SSD; repository reconciled
type: task
status: blocked
priority: high
milestone: M023
created: 2026-12-07
updated: 2026-12-07
tags: [proxmox, truenas, storage, hardware, maintenance]
depends_on: []
related: [M023, GUIDE-proxmox-hosts]
related_decisions: []
related_implementations: [terraform/stacks/k3s/variables.tf, terraform/stacks/postgresql/variables.tf, terraform/stacks/dns/variables.tf, terraform/stacks/edge/variables.tf, services/truenas/storage.yaml, services/truenas/apps/garage.yaml, services/truenas/vms/pbs.yaml]
related_tests: [terraform/stacks/k3s/tests/k3s.tftest.hcl, terraform/stacks/postgresql/tests/postgresql.tftest.hcl, terraform/stacks/dns/tests/dns.tftest.hcl, terraform/stacks/edge/tests/edge.tftest.hcl, tests/truenas-storage.py, tests/truenas-vms.py, tests/truenas.py, tests/observability.py]
tests_justification: ""
verification_commands: []
evidence: []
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
  - 'operator: the final TrueNAS configuration export in the external recovery copy'
  - 'operator: what becomes of the unused eUSB module'
  authorization: 'needs the operator: the final TrueNAS configuration export in the external recovery copy, and what becomes of the eUSB module'
  workstream: Infrastructure
---

<!--
Task: the operational unit that guides an agent through one implementation step.
Create when: work spans a session boundary or needs explicit verification evidence.
Status vocabulary: planned | in-progress | blocked | completed | cancelled.
Rules:
- Never mark completed without evidence (command output, test result, commit).
- If a command failed, record the failure. If nothing was verified, write "not verified".
- Keep summaries proportional: a small task needs two factual sentences, not a log.
- A feature or fix ships with its tests in the project's test framework, written in this task and listed in
  `related_tests`. If no test is possible, say why in `tests_justification`; `harness check` refuses a completed
  task that has implementation paths but neither.
-->

# Hardware maintenance of 2026-12-06: Proxmox boot disks, guest storage per node, TrueNAS fast-pool and boot disk

## Goal

One-time hardware refinement asked by the operator on 2026-12-06 ("Coordinated Homelab Hardware Maintenance"): each
of `pve-core` and `pve-compute` boots from a small NVMe disk and keeps its guests on a second NVMe; TrueNAS gets a
new pool on the freed 1 TB NVMe and boots from the Intel SSD instead of the eUSB module; the repository describes
the result so that no automation moves a disk back or recreates a guest.

## Context

- Operating facts and how to place a guest now: [Proxmox hosts](../docs/guides/proxmox-hosts.md),
  [TrueNAS guide](../docs/guides/truenas-metrics-alerts-and-apps-as-files.md), [Garage](../docs/guides/garage.md).
- Physical devices and serial numbers are in NetBox (ADR-016), not in Git. The step-by-step record with times,
  scripts and the TrueNAS configuration exports is in the workstation's private directory
  (`.local/reviews/hw-maintenance/`).
- Provider behaviour that makes the reconciliation necessary:
  [bpg/proxmox 0.112 reference](../docs/reference/external/bpg-proxmox-0-112-shared-nfs-storage-and-download-file.md)
  (a container whose root filesystem datastore differs from the configuration is replaced).

## What was done

| When (UTC) | Where | Result |
|------------|-------|--------|
| 2026-12-06 morning | `pve-core` | Proxmox copied (file level, new VG, new EFI entry) to a 256 GB NVMe; boots unattended after `GRUB_TIMEOUT_STYLE=countdown` (the firmware never counted the menu down without a keyboard) |
| 13:50–16:40 | `pve-compute` | Same method onto its 256 GB NVMe; its 28 guest volumes stay on `lab-vms` (2 TB NVMe) |
| 17:00–17:22 | `pve-core` | The 1 TB Samsung from `pve-compute` wiped and added as `core-vms` (lvmthin, 907 GiB); the nine volumes of its five guests moved there |
| 22:31–22:55 | TrueNAS | Former `pve-core` boot disk (1 TB NVMe) wiped, pool `fast-pool`; Garage, Forgejo, Plex, Nextcloud, qbit-vpn data, the Docker dataset, the system dataset and the PBS system zvol moved with snapshot, local replication and the product's own update calls |
| 23:46–00:12 | TrueNAS | `apps-pool` destroyed (operator's go); Intel SSD attached to `boot-pool`, one boot verified through its EFI entry, eUSB detached (operator's choice), second boot from the SSD alone verified |

Not part of the plan and recorded as they happened: `backup-pool` (USB disk) was suspended by an I/O fault at 16:07Z
and came back clean after `zpool clear` and a scrub; `pve-core` froze at 20:12Z and was power-cycled at 23:03Z
(TASK-106). `pve-infra` and `pve-lab` were each powered off once for a wipe that then happened on the NAS instead
(neither has a free slot for a 2280 NVMe); both were restored to their previous configuration.

## Acceptance criteria

- [x] Quorum, k3s control plane and Patroni kept a majority during every step; one disruptive operation at a time.
- [x] Every destructive step identified its disk by model, serial and size and had the operator's word.
- [x] `pve-core` and `pve-compute` boot unattended from the new disks; guests run from `core-vms` / `lab-vms`.
- [x] TrueNAS 25.10.7 (no upgrade) boots from the Intel SSD alone; all pools healthy; five apps running; Garage's
      inventory identical before and after; S3 self-test 14 of 14.
- [x] The roots that own guests on the two nodes name the live datastore; plans of vaultwarden, phase, ci-runner,
      storage and deploy-runner show no change.
- [x] With this change on `main` (3d1e123ce0): plans of k3s, postgresql, dns, edge, vaultwarden and deploy-runner show
      no change; the three TrueNAS plans show no change beyond the open TASK-066 items.
- [x] NetBox synchronized and `make netbox-docs` leaves the inventory page unchanged (the sync had been failing since
      2026-12-05 on a never-applied root; fixed on `main` 55ed1df5ea, applied from 8d659dde31; the regenerated page is
      in the change that carries this line).
- [x] The old Garage copy on `backup-pool` is deleted (operator, 2026-12-07).
- [ ] Operator: the final TrueNAS configuration export is in the external recovery copy; what becomes of the unused
      eUSB module.

## Verification

```
scripts/secrets.py run /pve-management -- make -s k3s-cluster-plan MGMT_INPUT_SOURCE=env K3S_CLUSTER_ALLOCATION_REVIEWED=yes
scripts/secrets.py run /pve-management -- make -s postgresql-plan MGMT_INPUT_SOURCE=env POSTGRESQL_ALLOCATION_REVIEWED=yes
scripts/secrets.py run /truenas -- make truenas-storage-plan
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| `terraform/stacks/*/tests/*.tftest.hcl` | a datastore is refused on the wrong node; per-guest value reaches disk and cloud-init drive | `tofu test` per root (merge gate) | passed in the worker's clone |
| `tests/truenas-storage.py`, `tests/truenas-vms.py`, `tests/truenas.py` | the files as the NAS is; a pool not listed is not read; `autostart` change is one call | `make truenas-storage-check truenas-vms-check truenas-check` | passed in the worker's clone |
| `tests/observability.py` | alert `ProxmoxNvmeHot` | `.venv/bin/python tests/observability.py` | passed in the worker's clone |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Proxmox cluster after all steps | 5 of 5 votes; k3s 3 Ready; Patroni leader and two standbys at lag 0; DNS and edge pairs answering | lead, read live | 2026-12-07 |
| TrueNAS boot | `BootCurrent` = the entry whose partition is the Intel SSD's EFI partition, twice; `boot-pool` one disk ONLINE | EFI variables read through the API | 2026-12-07 |
| Garage | 4 buckets, 0 objects, 8 keys before and after; plan "Garage matches"; self-test 14/14 | lead, read live | 2026-12-06 |
| Plans, five roots | "No changes" | `make <root>-plan` | 2026-12-07 |
| Plans after the merge: k3s, postgresql, dns, edge, vaultwarden, deploy-runner | "No changes" | `make <root>-plan`, main 3d1e123ce0 | 2026-12-07 |
| TrueNAS plans after the merge | storage and apps: no change; VM: only the serial and display items of TASK-066 | `make truenas-storage-plan truenas-plan truenas-vms-plan` | 2026-12-07 |
| CI on 3d1e123ce0 | Validate, Documentation validation, Wiki publication: success | Forgejo Actions | 2026-12-07 |
| NetBox after the maintenance | apply: 9 created, 31 updated, nothing deleted; plan again: 0 to create, 0 to update; the timer's unit reinstalled with its success metric. Review line left: `pve-compute` reports `wlp8s0`, the inventory lists `wlp9s0` (the bus number moved with the new disk; TASK-114) | `make netbox-apply`, `make netbox-plan`, `make netbox-autosync-install`, main 8d659dde31 | 2026-12-07 |
| Plans, k3s and postgresql on the previous `main` | proposed `datastore_id -> local-lvm` for four VMs: not applied, plan files deleted | the reason for this change | 2026-12-07 |
| Records pass (TASK-114) | status blocked with a program block: every criterion but the operator's is checked; 'Everything the lead can do is done' (completion summary) | completion summary | 2026-12-07 |

## Completion summary

_Not completed: one criterion is the operator's (the TrueNAS configuration export in the external recovery copy, the unused eUSB module). Everything the lead can do is done._
