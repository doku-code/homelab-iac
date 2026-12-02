---
id: M015
title: Recovery-critical services outside k3s
summary: Edge proxy pair, then Phase, observability, Forgejo, Authentik and Vaultwarden on their own Proxmox guests (ADR-020).
type: milestone
status: active
priority: high
created: 2026-12-01
updated: 2026-12-01
tags: [recovery, edge, proxmox]
related_tasks: [TASK-042, TASK-043, TASK-044, TASK-045, TASK-046]
related_decisions: [ADR-020, ADR-011, ADR-015, ADR-017]
related: []
depends_on: []
completion_criteria: []
---

# Recovery-critical services outside k3s

## Objective

What is needed to repair the k3s cluster, or must survive its outage, runs on its own Proxmox guest
([ADR-020](../docs/decisions/ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md)).

## Scope

In scope, in this order:

1. Edge proxy pair `infra-edge-01`/`infra-edge-02` ([TASK-042](../tasks/TASK-042-edge-proxy-pair-outside-k3s-infra-edge-01-and-infra-edge-02.md)).
2. Phase on `mgmt-secrets-01` (VM, Compose), database on the shared PostgreSQL ([TASK-043](../tasks/TASK-043-phase-on-its-own-vm-mgmt-secrets-01-under-docker-compose-beh.md)).
3. VictoriaMetrics, vmalert, Alertmanager, Loki and Grafana on `infra-observability-01` (VM) ([TASK-046](../tasks/TASK-046-observability-on-its-own-vm-infra-observability-01-with-vict.md)).
4. Forgejo on `mgmt-git-01` (container), from the TrueNAS app.
5. Authentik on `infra-identity-01` (VM, Compose) ([TASK-045](../tasks/TASK-045-authentik-on-its-own-vm-infra-identity-01-under-docker-compo.md)); `media.doku-lab.net` moves to the edge after it.
6. Vaultwarden on `mgmt-vault-01` (container) ([TASK-044](../tasks/TASK-044-vaultwarden-in-its-own-container-mgmt-vault-01-behind-the-ed.md)).

Out of scope:

- Renaming existing guests (`pg-0x`, `dns-0x`, the runners, `storage-01`): they take the new scheme when rebuilt.
- Applications that are not needed for recovery: they stay in k3s under Argo CD.

## Expected deliverables

- One OpenTofu root, one Ansible role, one Make section and one offline test per guest kind.
- Each name of a moved service in `ansible/vars/edge.yml`, answered by the edge's shared address.

## Dependencies

- A second copy of the data before a guest that holds the only one replaces the current deployment (Forgejo,
  the observability history, Vaultwarden's attachments): backups (M012) are not approved yet.
- The network port of `pve-management` (finding H1 of the performance audit) before more guests are placed there.

## Acceptance criteria

- [x] Edge pair in service and the names outside k3s moved to it.
- [x] Phase outside k3s; the cluster can be rebuilt with the secret store up.
- [x] Metrics, logs, alerts and dashboards outside k3s.
- [ ] Forgejo on a Proxmox guest under IaC.
- [x] Authentik outside k3s.
- [x] Vaultwarden outside k3s.
- [ ] With the three k3s servers stopped, every service above answers under its name.

## Verification evidence

| Criterion | Command / check | Result | Date |
|-----------|-----------------|--------|------|
| Edge pair | see TASK-042 | 16 names served from `192.168.0.21`; failover measured | 2026-12-01 |
| Phase | see TASK-043 | served from `mgmt-secrets-01` through the edge since 2026-12-02; reads verified; the proof with the cluster stopped is still owed | 2026-12-02 |
| Vaultwarden | see TASK-044 | served from `mgmt-vault-01` through the edge since 2026-12-02 | 2026-12-02 |
| Authentik | see TASK-045 | served from `infra-identity-01` through the edge since 2026-12-02; ten sign-in checks pass | 2026-12-02 |
| Observability | see TASK-046 | on `infra-observability-01` since 2026-12-02; 16 hosts write to it; a test alert reached Discord | 2026-12-02 |
| Forgejo, outage proof | | not verified | |

## Completion summary

_Not completed._
