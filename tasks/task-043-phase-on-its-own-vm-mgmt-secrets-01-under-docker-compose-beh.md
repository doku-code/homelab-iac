---
title: 'TASK-043 — Phase on its own VM: mgmt-secrets-01 under Docker Compose behind the edge pair'
description: 'The secret store leaves k3s: same release, keys and database on a VM, served by the edge proxy pair, so it is up while the cluster is repaired (ADR-020).'
published: true
tags:
- task
- blocked
- phase
- secrets
- docker-compose
- edge
- recovery
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-02T00:00:00.000Z'
---

# TASK-043 — Phase on its own VM: mgmt-secrets-01 under Docker Compose behind the edge pair

> **ID:** TASK-043 · **Type:** task · **Status:** blocked · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [9d2ad357bb91](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/9d2ad357bb9166d2de20370bae6d851b61457b4f/tasks/TASK-043-phase-on-its-own-vm-mgmt-secrets-01-under-docker-compose-beh.md) · `tasks/TASK-043-phase-on-its-own-vm-mgmt-secrets-01-under-docker-compose-beh.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-043-phase-on-its-own-vm-mgmt-secrets-01-under-docker-compose-beh.md)
>
> **Related:** [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) · [TASK-042 — Edge proxy pair outside k3s: infra-edge-01 and infra-edge-02 with a shared address](/tasks/task-042-edge-proxy-pair-outside-k3s-infra-edge-01-and-infra-edge-02)

## Goal

The secret store answers while the k3s cluster is down, because it no longer runs in it: Phase Console on the VM
`mgmt-secrets-01`, served by the edge proxy pair
([ADR-020](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k),
[M015](/milestones/m015-recovery-critical-services-outside-k3s)).

## Context

- Operator's word, 2026-12-01: Phase as "VM + Compose", name `mgmt-secrets-01`, and the go for the tasks of M015.
- What exists:

  | | |
  | --- | --- |
  | VM | `mgmt-secrets-01`, VM 308, `192.168.0.38`, 2 cores, 4 GiB, on `pve-compute` |
  | Phase | Console v2.79.0, the release of the chart: `backend`, `worker`, `frontend`, `redis` and a one-shot `migrations`, Docker Compose project in `/opt/phase` |
  | Data | none on the VM: database `phase` on the shared PostgreSQL (`192.168.0.60`, TLS); the PostgreSQL servers admit `192.168.0.38` |
  | Keys | the four bootstrap values of the store paths `/phase` and `/postgresql`, unchanged; on the VM in two root-only files |
  | Network | the containers use the VM's network; nftables admits the edge pair and the workstation on 3000 and 8000, Redis listens on the loopback; Docker adds no bridge and no packet rule |
  | Name | `https://phase.doku-lab.net` on the edge (`192.168.0.21`): the frontend, and `/service` to the backend without the prefix, LAN only |

- **Why `pve-compute` and not `pve-management`:** the management node's network port loses inbound packets
  (finding H1 of the [performance audit](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12)).
  The VM moves next to the workstation once that port is repaired (change `node` in the root's variables; the
  CPU type is one every node offers).
- The chart in k3s it replaced was removed on 2026-12-02.
- **Rebuilding the VM with the store down:** the four values are in the recovery bundle
  ([ADR-004](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap), `scripts/secrets.py`); with them
  in the environment, `make phase-plan`, `phase-apply`, `phase-hostkeys` and `phase-configure` need neither k3s nor
  Phase. The Proxmox token for the plan is in the bundle as well (`/pve-management`).

## Acceptance criteria

- [x] VM from an OpenTofu root, configured by one Ansible role; nothing but the four keys comes from outside Git.
- [x] Same release, keys and database as the chart: both instances answer the same requests.
- [x] `phase.doku-lab.net` served by the edge from the VM; the store's reads work through it.
- [x] The VM's firewall admits only the edge pair and the workstation; Redis is not reachable from the LAN.
- [x] Host metrics and logs of the VM collected (Alloy agent).
- [x] The probe of Phase in VictoriaMetrics follows the new path.
- [x] VM in NetBox.
- [x] The deployment in k3s removed: Argo CD application, namespace, `services/phase`, `make phase-deploy`
      (operator's word, 2026-12-02).
- [ ] VM moved to `pve-management` after its network port is repaired.
- [x] Proof by outage: with the three k3s servers stopped, `scripts/secrets.py` reads a path (2026-12-02).

## Verification

```
make phase-check && make edge-check && make dns-check && make observability-check && make netbox-check
scripts/secrets.py run /phase -- sh -c 'test -n "$PHASE_SERVER_SECRET"'
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| `terraform/stacks/phase/tests/phase.tftest.hcl` | VM 308 at `.38` without the Proxmox firewall bridge, own image copy, refusals (another address, a small VM, old environment) | `make phase-check` | PASS 2026-12-02, 3 runs |
| `tests/phase-vm.py` | release, name and database equal to the chart's; no database or proxy of its own; containers on the VM's network; Redis on the loopback with its own password file; password rule kept and restart-safe; keys only from the environment and root-only; firewall; edge route and DNS answer; Make guards | `make phase-check` | PASS 2026-12-02 |
| `tests/edge.py` | a part of a name served by another backend (`paths`), the Phase site | `make edge-check` | PASS 2026-12-02 |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Plan and apply | `Plan: 2 to add, 0 to change, 0 to destroy`; NetBox: VMID 308 and `192.168.0.38/24` free; `Apply complete! Resources: 2 added`; host key pinned by two channels | `make phase-plan`, `phase-apply`, `phase-hostkeys` | 2026-12-02 |
| PostgreSQL admits the VM | dry run: the firewall line and Patroni's client list only; applied with a reload, no restart: `pg-01` leader, `pg-02` and `pg-03` streaming with no lag, 11 Argo CD applications healthy; the VM reaches `192.168.0.60:5432` | `make postgresql-configure` | 2026-12-02 |
| Configuration | first attempt failed on a validation flag this Compose release does not have (nothing started); second run `changed=4`, backend and frontend healthy at once | `make phase-configure` | 2026-12-02 |
| On the VM | `backend`, `worker`, `frontend`, `redis` up with 0 restarts, `migrations` exited 0; listeners: 3000, 8000, Redis on `127.0.0.1` only; 1.0 of 3.9 GiB used; no Docker packet rule | `docker compose ps`, `ss`, `iptables-save` | 2026-12-02 |
| Same answers | `/` 307, `/login` 200, `/api/health` 200, `/service/…/health` 200 and `/service/public/` 200 through the cluster and through the edge | `curl --resolve` | 2026-12-02 |
| Switch | `changed=4` on both resolvers; the name answers `192.168.0.21`; three paths read through `scripts/secrets.py` (values present, never printed); Console `/login` 200 from `.21` | `make dns-configure`, `scripts/secrets.py run` | 2026-12-02 |
| Monitoring agent | Alloy installed on the VM, `changed=9`, active | `make observability-agents` (limited to the VM) | 2026-12-02 |
| Probe | `probe_success` 1 and HTTP 200 for `https://phase.doku-lab.net/api/health`, asked from the cluster through the edge | VictoriaMetrics, after `b4289d7` | 2026-12-02 |
| Host metrics | the agent's writes were refused (HTTP 403): the write routes admit a list of senders; `192.168.0.38/32` added, then metrics write 204, no agent error, memory and disk series of `mgmt-secrets-01` present (3.9 GiB, root 19 % used) | `services/observability/access.yaml`, `1e17a5c` | 2026-12-02 |
| NetBox | `mgmt-secrets-01` with its role, both edge containers and the shared address present; plan empty | `netbox-autosync`, API | 2026-12-02 |
| Outage proof | with all three k3s servers stopped: `scripts/secrets.py run /ingress` reads its value (not printed), the console answers 307 to its login page through the edge, at +1, +6 and +10 min | `qm shutdown` of the three k3s servers 22:37-22:49 (M015), `.local` probe | 2026-12-02 |

## Completion summary

Remaining: move the VM to `pve-management` once its network port is repaired (the new cable changed nothing; another
network adapter is the next step, see the known issue).
