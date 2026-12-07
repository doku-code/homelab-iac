---
id: TASK-058
title: 'First operational workflow: provision a disposable Linux VM from one CLI'
summary: 'One command: NetBox allocation, Phase credentials, OpenTofu, Ansible, monitoring and verification of a disposable VM, then teardown.'
type: task
status: completed
priority: high
milestone: M019
created: 2026-12-04
updated: 2026-12-07
tags:
- program
depends_on:
- TASK-050
- TASK-052
- TASK-057
- TASK-061
related:
- ARCH-dokulab-program
- ADR-021
related_decisions: []
related_implementations: []
related_tests:
- tests/disposable-vm.py
tests_justification: ''
verification_commands:
- .venv/bin/python tests/disposable-vm.py
- DISPOSABLE_OWNER=lead DISPOSABLE_SIZE=small DISPOSABLE_TTL=2h make disposable-vm-up DISPOSABLE_VM_APPROVED=yes
- DISPOSABLE_NAME=lab-disp-01 DISPOSABLE_OWNER=lead make disposable-vm-down DISPOSABLE_VM_APPROVED=yes
evidence:
- '2026-12-04 run 1 (23:13Z) and run 2 (23:34Z): lease, plan check, apply, Ansible succeeded; verification failed on cloud_init_done and metrics_node_load1; run 1 tore down cleanly, run 2 kept the VM for diagnosis and was torn down by make disposable-vm-down (exit 0)'
- 'causes: cloud-init status --wait exits 2 with extended_status degraded done and errors [] (deprecation of the user key Proxmox writes): fixed in f05a03677 with a test; the edge proxies answered 403 to the VM (the rule for 192.168.0.240/29, commit 1f75c72a4, had not been applied): applied with edge-configure on 2026-12-04'
- '2026-12-05 run 3: up 23:59:52Z to 00:17:24Z exit 0, slot lab-disp-01, VMID 901, 192.168.0.241; checks vm_running, guest_agent_address, ssh_hostname, cloud_init_done, services_active, metrics_node_load1, netbox_active all true; VictoriaMetrics held 7 samples of node_load1 for the instance; down 00:20:23Z to 00:20:32Z exit 0, vmid_absent and volumes_absent true, lease released (list shows no lease, no local directory)'
- '2026-12-05 run 4, up and down in one unattended unit: up 00:22:48Z to 00:39:32Z exit 0 with the same seven checks true (tofu apply 00:23:01Z to 00:38:08Z: 15 min 7 s waiting for the guest agent), down 00:39:33Z to 00:39:41Z exit 0, vmid_absent and volumes_absent true'
- 'not exercised live: two concurrent requests for the same slot (covered by tests/disposable-vm.py test_lock and the SDK lease tests); sizes other than small'
- '2026-12-07 first measured live run of the workflow (audit A4-04), from main 5157a574: make disposable-vm-up with owner lead, size medium, TTL 24h: exit 0 in 200 s; slot lab-disp-01 (VM 901, 192.168.0.241) on pve-lab from media:import/debian-13-genericcloud-amd64-20261116-2664.qcow2; preflight (node online, free memory, media storage, image, slot free) and verification (VM running, guest agent address, SSH hostname, cloud-init done, services active, node_load1 in VictoriaMetrics, lease active in NetBox) all true; the plan''s SHA-256 recorded in the run''s JSON. Used by TASK-070''s restore drill; make disposable-vm-down still to be run and timed.'
- '2026-12-07 measured live on pve-lab: disposable-vm-down of lab-disp-01 in 128 s, the next disposable-vm-up (medium, 24h) in 123 s, both exit 0 (logs .local/reviews/rollout-070/15a, 15b).'
program:
  repo: Homelab/homelab-iac
  stage: done
  agent: lead
  workspace: ~/homelab-iac
  branch: main
  pr: ''
  ci: passed
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-04: ADR-021 (disposable sandbox resources)'
  workstream: Operational Workflows
---

# First operational workflow: provision a disposable Linux VM from one CLI

## Goal

The first vertical capability of the program: a person or agent gets a verified, monitored VM in one step and can remove it.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Design (2026-12-04, vm-workflow-design agent, accepted by the lead)

- Command: `make disposable-vm-up DISPOSABLE_VM_APPROVED=yes DISPOSABLE_OWNER=<who> [DISPOSABLE_SIZE=small|medium] [DISPOSABLE_TTL=24h]`,
  `disposable-vm-down DISPOSABLE_NAME=lab-disp-0N`, `disposable-vm-list`, offline `disposable-vm-check`; each wraps
  `doku-secrets run /pve-management /netbox -- scripts/disposable-vm.py up|down|list`; JSON on stdout
  (name, vmid, node, address, lease, owner, expires, plan SHA256, checks), exit codes 0/2 guard/3 conflict/4 verify.
- State: code-only root `terraform/stacks/disposable-vm` (local backend, as ci-disposable), one state per lease in
  `.local/disposable/<name>/`; no workspaces; an flock serialises claims.
- Slots: `lab-disp-01..04`, VMID 901–904, 192.168.0.241–.244 (192.168.0.240/29 above the DHCP pool), pve-lab only,
  sizes small (1 core, 1 GiB, 8 GB) and medium (2, 2 GiB, 16 GB); existing Debian cloud image on pve-lab, no download.
- Up: preflight (read-only) → `doku-netbox lease acquire` (IP reserved→active, VM record active with lease fields) →
  plan + policy guard (exactly one VM create matching the lease) + allocation check → apply that plan → pin host key →
  `configure-disposable-vm.yml` (headless_baseline, alloy_agent with label `lifecycle=disposable`) → verification.
- Down: ownership guards (lease file, lease id in the VM description, `disposable` tag, node, VMID range) → destroy
  plan guarded to one delete → apply → `doku-netbox lease release` (record offline, IP reserved; nothing deleted) →
  teardown verification → archive the lease directory.
- Verification: running VM with the guest agent reporting the address, SSH with the pinned key, cloud-init done,
  services active, `node_load1` in VictoriaMetrics within 3 minutes, NetBox record; after down: empty state, no
  VMID or volumes, slot reserved, series stale, known_hosts cleaned.
- Prerequisites: 192.168.0.240/29 in `edge_managed_hosts` (`ansible/vars/edge.yml`), `HostSilent` excludes
  `lifecycle="disposable"`.
- Decisions: lease logic in doku-netbox v0.2.0 (TASK-061); destroying the workflow's own VM after the ownership
  guards pass is routine under ADR-021 (disposable sandbox resources); no DNS name in v1; workstation only in v1
  (running on deploy-runner-01 would extend that runner's Proxmox access, which the operator decides later); no new credential; slots
  accepted after a read-only check of pfSense static mappings and NetBox.
- Work packages: A root and mocked tests; B NetBox inventory, edge CIDR, Alloy label, alert, tests; C orchestrator
  script, playbook, Make section, tests, guide.

## Acceptance criteria

- [x] Command and Make target using only published SDK versions and the module tag
- [x] Allocation from NetBox, credentials from Phase, apply and configure, monitoring target present, post-deployment checks pass
- [x] Teardown removes the VM and its NetBox records' allocation flag; run recorded twice on pve-lab
- [x] Windmill form calling the same versioned entry point listed as the follow-up (TASK-084)

## Verification

Commands are fixed when the work is assigned; the release and consumer checks are run by the lead.

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Slots free (read-only) | VMIDs 900–909 absent from the cluster resources; pfSense DHCP pool .100–.199 and no static mapping in .240/29; .241–.244 do not answer; NetBox has no address in .240/29 and no `lab-disp` record; Debian 13 cloud image present in pve-lab `local:import` | Proxmox API, pfSense configuration, NetBox read token | 2026-12-04 |
| Package B (slots, edge, monitoring) | 1f75c72 edge sources += 192.168.0.240/29 (used only by the metrics and logs write routes); af10703 `alloy_agent_external_labels` (rendering unchanged without it), HostSilent skips lifecycle="disposable"; 90e0f73 NetBox prefix, role and four reserved slot addresses. Verified as claude-worker: tests edge, observability, netbox and 6 others pass, check-quality, harness check, gitleaks on history clean. Not applied live yet (edge-configure and NetBox sync come with the first run) | integrate/task-058b | 2026-12-04 |
| Package C (orchestrator) | scripts/disposable-vm.py, configure-disposable-vm.yml, Make section disposable-vm-up/down/list/check (approval and owner required, inputs only as checked environment variables), tests with 12 create-side and 6 delete-side plan-guard fixtures (exact reasons), fake Proxmox and fake doku-netbox, guide. Independent safety review: no blocker (no path destroys anything outside the leased slot; strict plan guard; plan SHA256 re-checked before apply), 5 should-fix and 4 nits, all closed and re-reviewed; added: lease confirmation with `doku-netbox lease show` right before every apply (create needs leased, destroy accepts leased or expired with our lease id). Verified as claude-worker: 10 offline tests, every playbook syntax check, check-quality, harness check, docs maps, gitleaks history scan clean. Not run live (needs package A) | integrate/task-058c | 2026-12-04 |
| Package A (root) | terraform/stacks/disposable-vm over doku-tofu-modules v1.1.0: inputs and cross-validations per slot (name/vmid/address tied, node pve-lab only, sizes small/medium, lease id and image patterns as the orchestrator), description carries the lease id, outputs ansible_inventory and vm; offline CI step (fmt, init -backend=false against the public module, validate, mocked tofu test). A plan of the real root generated offline (make-root-plan.sh, refresh off, invalid endpoint) passes the orchestrator's plan guard with no violation and is refused for another slot or lease. Review (review-058a): 2 should-fix (terraform-validate skip list; orchestrator accepted RSA/ECDSA keys the root refuses, wasting a lease) and 4 nits, all fixed, re-review ship. As claude-worker: tofu test 18 passed against the public module, tests/disposable-vm.py passed, check-quality, harness check, gitleaks | integrate/task-058a | 2026-12-04 |
| First live lifecycle | `make disposable-vm-up` (owner lead, small, 2h): lease 9d86055c in NetBox, OpenTofu created lab-disp-01 (VMID 901, .241), Ansible ok=21 changed=13 failed=0; the run was then killed during its final verification by Claude Code's memory-pressure reaper (not a failure of the workflow), so no JSON result. The lead ran the same checks read-only: hostname, cloud-init done, qemu-guest-agent/timesyncd/alloy/ssh active, sshd key-only and no root login. `make disposable-vm-down`: exit 0, checks known_hosts_cleaned, state_empty, vmid_absent, volumes_absent, slot_reserved all true. Still to show: one uninterrupted `up` with its JSON result | lead, live | 2026-12-04 |

## Completion summary

`make disposable-vm-up` and `make disposable-vm-down` run the whole lifecycle on `pve-lab` from one entry point
(`scripts/disposable-vm.py`): a lease on a free slot from NetBox (`doku-netbox`), the Proxmox token from Phase, the
OpenTofu root on the published module tag, host key pinning, Ansible with monitoring enrolment, seven verification
checks, and a teardown that removes the VM, its volumes and the lease. Two full runs passed on 2026-12-05. Two
defects found by the first live runs are fixed: cloud-init's "done with a deprecation warning" was read as a
failure, and the edge proxies had not yet received the rule admitting the disposable addresses to the metrics and
logs write paths. A run takes about 17 minutes, 15 of them waiting for a guest agent that Ansible installs later:
[TASK-083](TASK-083-disposable-vm-provisioning-waits-15-minutes-for-a-guest-agen.md). The Windmill form is
[TASK-084](TASK-084-windmill-form-for-the-disposable-vm-workflow-same-versioned.md).
