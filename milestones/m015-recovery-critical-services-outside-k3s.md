---
title: M015 — Recovery-critical services outside k3s
description: Edge proxy pair, then Phase, observability, Forgejo, Authentik and Vaultwarden on their own Proxmox guests (ADR-020).
published: true
tags:
- milestone
- active
- recovery
- edge
- proxmox
editor: markdown
date: '2026-12-02T00:00:00.000Z'
dateCreated: '2026-12-01T00:00:00.000Z'
---

# M015 — Recovery-critical services outside k3s

> **ID:** M015 · **Type:** milestone · **Status:** active · **Updated:** 2026-12-02 · **Source:** Homelab/homelab-iac · commit [c94b4b3a172d](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/c94b4b3a172da0a030432401839dbf54efcac987/milestones/M015-recovery-critical-services-outside-k3s.md) · `milestones/M015-recovery-critical-services-outside-k3s.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M015-recovery-critical-services-outside-k3s.md)
>
> **Related:** [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [TASK-042 — Edge proxy pair outside k3s: infra-edge-01 and infra-edge-02 with a shared address](/tasks/task-042-edge-proxy-pair-outside-k3s-infra-edge-01-and-infra-edge-02) · [TASK-043 — Phase on its own VM: mgmt-secrets-01 under Docker Compose behind the edge pair](/tasks/task-043-phase-on-its-own-vm-mgmt-secrets-01-under-docker-compose-beh) · [TASK-044 — Vaultwarden in its own container: mgmt-vault-01 behind the edge pair](/tasks/task-044-vaultwarden-in-its-own-container-mgmt-vault-01-behind-the-ed) · [TASK-045 — Authentik on its own VM: infra-identity-01 under Docker Compose behind the edge pair](/tasks/task-045-authentik-on-its-own-vm-infra-identity-01-under-docker-compo) · [TASK-046 — Observability on its own VM: infra-observability-01](/tasks/task-046-observability-on-its-own-vm-infra-observability-01-with-vict)

## Objective

What is needed to repair the k3s cluster, or must survive its outage, runs on its own Proxmox guest
([ADR-020](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k)).

## Scope

In scope, in this order:

1. Edge proxy pair `infra-edge-01`/`infra-edge-02` ([TASK-042](/tasks/task-042-edge-proxy-pair-outside-k3s-infra-edge-01-and-infra-edge-02)).
2. Phase on `mgmt-secrets-01` (VM, Compose), database on the shared PostgreSQL ([TASK-043](/tasks/task-043-phase-on-its-own-vm-mgmt-secrets-01-under-docker-compose-beh)).
3. VictoriaMetrics, vmalert, Alertmanager, Loki and Grafana on `infra-observability-01` (VM) ([TASK-046](/tasks/task-046-observability-on-its-own-vm-infra-observability-01-with-vict)).
4. Forgejo on `mgmt-git-01` (container), from the TrueNAS app.
5. Authentik on `infra-identity-01` (VM, Compose) ([TASK-045](/tasks/task-045-authentik-on-its-own-vm-infra-identity-01-under-docker-compo)); `media.doku-lab.net` moves to the edge after it.
6. Vaultwarden on `mgmt-vault-01` (container) ([TASK-044](/tasks/task-044-vaultwarden-in-its-own-container-mgmt-vault-01-behind-the-ed)).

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
- [x] With the three k3s servers stopped, every service above answers under its name (Forgejo still on TrueNAS,
      which answered too).

## Verification evidence

| Criterion | Command / check | Result | Date |
|-----------|-----------------|--------|------|
| Edge pair | see TASK-042 | 16 names served from `192.168.0.21`; failover measured | 2026-12-01 |
| Phase | see TASK-043 | served from `mgmt-secrets-01` through the edge since 2026-12-02; reads verified, also with the cluster stopped (below) | 2026-12-02 |
| Vaultwarden | see TASK-044 | served from `mgmt-vault-01` through the edge since 2026-12-02 | 2026-12-02 |
| Authentik | see TASK-045 | served from `infra-identity-01` through the edge since 2026-12-02; ten sign-in checks pass | 2026-12-02 |
| Observability | see TASK-046 | on `infra-observability-01` since 2026-12-02; 16 hosts write to it; a test alert reached Discord | 2026-12-02 |
| Outage proof | `qm shutdown` of VMs 310, 311, 312 (all three k3s servers) at 22:37, started again at 22:49; a read-only probe before, at +1, +6 and +10 min, and after (DNS on .20/.70/.71, each name through the edge with a verified certificate, a Phase read from the workstation, fresh metrics and logs, Alertmanager, Patroni) | with the cluster down: 17 of 17 checks pass at +1 and +6 min. Authentik health and login page, Grafana and its redirect to Authentik, Vaultwarden, Phase console and a secret read, Forgejo, Nextcloud, Home Assistant, Proxmox, Jellyfin all answer; 13 hosts outside k3s keep writing metrics and logs; PostgreSQL leader with 2 streaming replicas. `HostSilent` fired for the three servers and reached Discord (2 notifications, 0 failed). After the start: 3 nodes Ready in 57 s, 9 Argo CD applications Synced and Healthy in 92 s, 10 sign-in checks ok, every alert resolved | 2026-12-02 |
| Finding of the proof | same run | pfSense, the switch and TrueNAS went silent with the cluster (`HostSilent pfsense`, `SwitchSilent`, `TrueNASSilent` pending): their scrapes, and every network and service probe, ran in the cluster's collector. Fixed the same day: `services/observability/infrastructure.alloy` runs on the observability VM's agent, which writes there locally (TASK-046). TrueNAS's two exporters are still in k3s | 2026-12-02 |
| Second outage proof | second stop 23:22-23:35 (M015), with scoped Alertmanager silences for what must break | Grafana and Proxmox signed in through Authentik with the cluster down; after 11 min the switch, pfSense, the edge pair and every network probe still fresh, no unsilenced alert. Back in 62 s (nodes) and 103 s (9 applications), 10 of 10 sign-in checks | 2026-12-02 |
| Forgejo | | not moved: data on TrueNAS, no backup approved yet | |

## Completion summary

_Not completed._ Remaining: Forgejo on `mgmt-git-01` (needs a second copy of its data first);
`media.doku-lab.net` to the edge (forward authentication on the edge proxy); TrueNAS's exporters off k3s.
