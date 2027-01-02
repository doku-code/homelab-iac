---
id: ARCH-platform
title: "Platform architecture: hosts, layers, owners, and what happens when a part is down"
summary: "The whole system on one page: hosts today and target (pve-rack, pve-k3s-01 to 03), layers and owners, outage effects, recovery order."
type: architecture
status: current
importance: 5
created: 2026-11-12
updated: 2027-01-01
tags: [architecture, platform, rebuild]
component: platform
topics: [hosts, pve-rack, pve-k3s, proxmox, cluster, layers, owners, outage, nas, recovery, k3s, argocd, storage, truenas, postgresql, phase, forgejo, opentofu, ansible]
applies_to: [terraform, ansible, kubernetes]
related: [DOC-project-overview, INV-legacy-inventory, INV-new-proxmox-cluster-inventory, GUIDE-handoff]
related_decisions: [ADR-001, ADR-003, ADR-004, ADR-005, ADR-007, ADR-008, ADR-010, ADR-011, ADR-012, ADR-014, ADR-015, ADR-016, ADR-017, ADR-020, ADR-023, ADR-024, ADR-025, ADR-030, ADR-034, ADR-036, ADR-037]
related_implementations: []
---

# Platform architecture

## Overview

DokuLab is one house network with a small Proxmox cluster, a NAS and a router, described in this repository and
rebuilt one piece at a time ([ADR-001](../decisions/ADR-001-rolling-infrastructure-rebuild.md)). Git says what should
exist. OpenTofu creates the guests, Ansible configures them, Argo CD runs the applications on k3s.

One rule shapes the layout: **what is needed to repair a layer does not run on that layer.** The secret store, sign-on,
monitoring, DNS, the database and the edge proxies therefore run outside k3s.

This page describes the system. What is being worked on now is in the [handoff](../handoff.md).

## Structure

```text
people and agents -> OpenProject (what to do)
                  -> Forgejo (what should exist: code, decisions, CI)
                       |
                       +-> Argo CD ------------------------------------> applications on k3s
                       +-> workstation: OpenTofu -> guests -> Ansible -> services outside k3s

  applications      on k3s: NetBox, OpenProject, Windmill, Wiki.js, Penpot, Homepage ...
  outside k3s       DNS pair, edge pair, Phase, Authentik, Vaultwarden, monitoring, network boot
  data              PostgreSQL (3 members), storage-01 (k3s volumes), Garage on the NAS (objects)
  guests            virtual machines and containers on Proxmox VE
  hosts             Proxmox cluster doku-lab, standalone Proxmox hosts, TrueNAS, pfSense, switch
```

### Layers and owners

Each layer has one owner; a tool never writes what another layer owns.

| Layer | What it is | Owner | Decision |
|---|---|---|---|
| Network | one LAN, no VLAN for now; pfSense is router, firewall and the only DHCP server | the operator | |
| Physical installation | network boot, then the official Proxmox VE installer | `doku_proxmox_bootstrap`, one approval per machine | [ADR-036](../decisions/ADR-036-bare-metal-provisioning-uses-the-official-proxmox-network-in.md) |
| Hypervisors | cluster `doku-lab` and standalone hosts | Proxmox VE | [ADR-010](../decisions/ADR-010-new-proxmox-cluster-on-pve-management.md) |
| Guests | virtual machines and containers | OpenTofu creates, Ansible configures | [ADR-003](../decisions/ADR-003-opentofu-for-new-infrastructure.md) |
| Services outside k3s | what repairs the cluster or must survive its outage, one guest each | OpenTofu and Ansible | [ADR-020](../decisions/ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md) |
| Applications | everything else, on k3s, one replica each for now | Argo CD, from `services/` | [ADR-011](../decisions/ADR-011-k3s-first-argocd-headlamp.md) |
| Databases | PostgreSQL with Patroni, three members, one address | Ansible | [ADR-015](../decisions/ADR-015-postgresql-runs-on-three-patroni-vms-outside-k3s.md) |
| k3s volumes | NFS from `storage-01`, on NVMe; never from TrueNAS | OpenTofu, Ansible, CSI | [ADR-012](../decisions/ADR-012-external-nvme-storage-truenas-backups.md) |
| Objects | S3 buckets in Garage, on TrueNAS | `services/garage/buckets.yaml` | [ADR-023](../decisions/ADR-023-data-services-postgresql-first-on-the-shared-cluster-garage.md) |
| Secrets | Phase; an encrypted recovery bundle for the bootstrap paths | `scripts/secrets.py` | [ADR-004](../decisions/ADR-004-secrets-phase-runtime-sops-bootstrap.md) |
| Sign-on | Authentik; every service keeps a local administrator | applications in Git, people in Authentik | [ADR-017](../decisions/ADR-017-authentik-is-the-single-sign-on-of-the-platform-declared-in.md) |
| Names and entry | AdGuard Home pair; Traefik in k3s for its applications, the edge pair for everything else | Ansible, Argo CD | [ADR-020](../decisions/ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md) |
| Inventory and addresses | NetBox: physical devices, addresses, hardware | Git, people and discovery, field by field | [ADR-016](../decisions/ADR-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f.md), [ADR-034](../decisions/ADR-034-field-level-ownership-of-physical-infrastructure-data.md), [ADR-037](../decisions/ADR-037-physical-identity-and-hardware-inventory-in-netbox.md) |
| Source and CI | Forgejo, on TrueNAS; validation runners hold no infrastructure credential | Git | [ADR-014](../decisions/ADR-014-dedicated-forgejo-deployment-runner.md), [ADR-025](../decisions/ADR-025-ci-execution-architecture-one-validation-label-on-a-general.md) |
| Monitoring | VictoriaMetrics, Loki, Grafana, alerts | Ansible; agents on every guest | [ADR-020](../decisions/ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md) |
| Backups | Proxmox Backup Server and `backup-pool`, on TrueNAS | [backup and recovery](backup-and-recovery.md) | [ADR-024](../decisions/ADR-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien.md) |
| Work and forms | OpenProject holds the backlog; Windmill runs forms and schedules and is never required | the operator and the lead | [ADR-030](../decisions/ADR-030-openproject-owns-the-operational-backlog-after-the-cutover-g.md), [ADR-005](../decisions/ADR-005-windmill-service-catalog.md) |

**TrueNAS has three jobs:** it receives every durable backup, it serves Garage's objects, and it still runs Forgejo,
Nextcloud and Plex. It never serves k3s volumes or the shared PostgreSQL.

**The workstation** is `agent-compute-01`, a VM on `pve-compute`. It holds the OpenTofu states and applies
infrastructure. Heavy validation runs on `pve-compute`, not on the other hosts.

### Hosts

| Host | Address | Today | Target |
|---|---|---|---|
| `pve-core` | .11 | cluster; main infrastructure guests | stays |
| `pve-compute` | .14 | cluster; heavy work, workstation, runners, `storage-01` | stays; later replaced by a server platform, which will be another device |
| `pve-k3s-01`, `-02`, `-03` | not installed | | join the cluster; each carries one k3s server and one PostgreSQL member |
| `pve-management` | .10 | cluster; Phase, Vaultwarden, one k3s server, monitoring for now | leaves; the machine becomes the dedicated pfSense router |
| `pve-lab` | .16 | cluster; a buffer, nothing the platform cannot lose | leaves |
| `pve-rack` | .12 | out of the cluster, to be installed (the former `pve-infra`, same machine) | standalone for good; rack display and rack tools |
| `pve-test` | not installed | | standalone; today's pfSense machine, for experiments |
| TrueNAS | .13 | NAS | stays |

The cluster has four members and needs three to keep its quorum. The target is five: `pve-core`, `pve-compute` and the
three `pve-k3s` hosts.

**Order.** (1) `pve-rack`. (2) `pve-k3s-01`, then `pve-lab` is emptied. (3) `pve-k3s-02`, then `pve-management` is
emptied. (4) `pve-k3s-03`. (5) The router moves, `pve-test` is installed, `pve-compute` is replaced.

**Rules for the move.**

- A host is emptied only after its replacement is verified. Each physical step has its own approval.
- Powering off `pve-rack` interrupts nothing essential: no DNS, proxy, k3s, database, sign-on or main monitoring there.
- An installed host is standalone. Joining the cluster is a separate operation.
- On a `pve-k3s` host the installation writes the system disk only. A second NVMe is separate storage for the guests.
- No network segmentation and no external quorum device until a need is shown.
- One disk and one cluster link per host: no physical high availability is claimed.

### When something is down

| Down | Stops | Keeps working |
|---|---|---|
| k3s | its applications (NetBox, OpenProject, wiki, Homepage, Windmill) | DNS, edge names, Phase, Authentik, Vaultwarden, monitoring, Forgejo, PostgreSQL |
| TrueNAS | Forgejo, Garage's objects, backups, network installation, Nextcloud, Plex | guests, k3s and what it already runs, PostgreSQL |
| PostgreSQL | Phase, Authentik, Vaultwarden, Grafana and most applications | DNS, edge, k3s itself; the recovery bundle replaces Phase |
| Phase | deployments that need a secret | everything that runs; the recovery bundle holds the bootstrap secrets |
| NetBox, OpenProject or Windmill | their own functions | every deployment: no OpenTofu root needs them |
| The workstation | deployments | everything that runs |

**Recovery order:** Git and the recovery bundle, then the backup server and Garage, the edge pair, PostgreSQL, Phase,
DNS and k3s, then the applications ([details](backup-and-recovery.md#key-flows)).

### Physical hosts: from the network to the inventory

One path for every host ([ADR-036](../decisions/ADR-036-bare-metal-provisioning-uses-the-official-proxmox-network-in.md),
[ADR-037](../decisions/ADR-037-physical-identity-and-hardware-inventory-in-netbox.md)):

```text
network boot -> read-only discovery -> matched in NetBox -> plan -> the operator's approval, once
             -> official Proxmox installer -> verified over SSH -> NetBox updated -> Ansible
```

| Concern | Owner |
|---|---|
| Address and boot file | pfSense, the only DHCP server |
| Boot menu, authorized answer | `infra-provisioning-01`, a small VM outside k3s |
| Boot images | Garage, private bucket |
| Which machine this is, what is inside it | NetBox |
| Installation | the official Proxmox VE installer |
| Plan, disk protection, verification | `doku_proxmox_bootstrap` |
| Root password | Phase, set over SSH after the installation |

Seeing a machine, recognizing it and being allowed to erase its disk are three separate things. USB is the fallback, with
the same plan and checks. How to run it: [network provisioning](../guides/network-provisioning.md).

### Repository layout

Infrastructure code keeps the `terraform/` tree: new roots are OpenTofu roots under
`terraform/stacks/<host>-<purpose>/` calling the shared modules
([shared building blocks](../guides/shared-building-blocks.md)); legacy roots stay on Terraform
until migrated ([ADR-007](../decisions/ADR-007-archive-legacy-workflow-keep-live-roots.md)).
Ansible roles under `ansible/roles/`, workflows under `.forgejo/workflows/`, Kubernetes manifests and
Helm values in `services/`, reconciled by Argo CD.

### State

OpenTofu state is local on the operator workstation (`agent-compute-01` since 2026-12-20, `mgmt-control-01` before), one writer at a time, never
in Git. A shared backend is decided only when the dedicated runner must apply (TASK-010, M003).

## Key flows

- **New service:** define the deployment (manifests or Helm values) → Argo CD reconciles it on k3s →
  PVCs from the external NVMe-backed StorageClass → database and role on the central PostgreSQL →
  secrets from Phase → ingress/DNS → health check. Windmill may trigger the
  workflow; every step stays runnable from the workstation.
- **Migrate a service (M010):** deploy the replacement, copy its data, configure database and secrets,
  validate, cut over, retire the old workload only after validation.
- **Change a service on k3s:** edit its values or manifests in `services/<name>/` → merge to `main` → Argo
  CD applies it (applications: `services/argocd/apps/`). A new service adds a directory, an Application, and
  a Make target only if it needs a Secret from the secret store.
- **Inventory:** a root is applied from its own variables → `make netbox-discover` snapshots Proxmox
  read-only → `make netbox-plan` shows the difference and what needs a decision → `make netbox-apply`
  writes it. Ansible runs across roots read `ansible/inventories/netbox.yml`; each root's own
  configuration run keeps the inventory from its OpenTofu output, so nothing needs NetBox to be rebuilt.
- **Reclaim a host:** its replacement is verified → its guests have moved → it leaves the cluster → network installation
  ([procedure](../guides/network-provisioning.md)) → verified as a standalone host. Joining the cluster, if it is meant to, is a
  separate approved operation.

## Constraints

- No apply/destroy, reinstall, cluster, storage, network, firewall or credential change without
  explicit operator approval of that operation.
- Never destroy an original workload or its data before the replacement works.
- Single-host storage is never labelled HA; no Ceph on too few nodes.
- Validation runners receive no infrastructure credentials.
- Verify licences and self-hosting support (Phase, operators, charts) when their milestone starts.
