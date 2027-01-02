---
title: Platform architecture
description: 'The whole system on one page: hosts today and target (pve-rack, pve-k3s-01 to 03), layers and owners, outage effects, recovery order.'
published: true
tags:
- architecture
- current
- platform
- rebuild
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2026-11-12T00:00:00.000Z'
---

# Platform architecture

> **ID:** ARCH-platform · **Type:** architecture · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [f8fac9863db1](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f8fac9863db1d85688ca9bee58454b9605b96961/docs/architecture/platform.md) · `docs/architecture/platform.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/architecture/platform.md)
>
> **Related:** [homelab-iac — project vision and overview](/docs/project-overview) · [Legacy homelab inventory](/docs/investigations/legacy-inventory) · [New Proxmox cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) · [Current handoff and next steps](/docs/handoff) · [ADR-001: Rolling infrastructure rebuild](/docs/decisions/adr-001-rolling-infrastructure-rebuild) · [ADR-003: OpenTofu for new infrastructure](/docs/decisions/adr-003-opentofu-for-new-infrastructure) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [ADR-005: Windmill over a versioned service catalog](/docs/decisions/adr-005-windmill-service-catalog) · [ADR-007: Archive the legacy workflow, keep live roots](/docs/decisions/adr-007-archive-legacy-workflow-keep-live-roots) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [ADR-010: New Proxmox cluster founded on pve-management](/docs/decisions/adr-010-new-proxmox-cluster-on-pve-management) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [ADR-014: Dedicated Forgejo deployment runner](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner) · [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [ADR-024: Proxmox Backup Server on TrueNAS, client-side encryption, the cluster side as a controlled operation](/docs/decisions/adr-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien) · [ADR-025: CI execution architecture](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general) · [ADR-030 — OpenProject owns the operational backlog after the cutover; Git keeps desired state, decisions and evidence](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g) · [ADR-034 — Field-level ownership of physical infrastructure data](/docs/decisions/adr-034-field-level-ownership-of-physical-infrastructure-data) · [ADR-036 — Bare-metal provisioning uses the official Proxmox network installer](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in) · [ADR-037 — Physical identity and hardware inventory in NetBox](/docs/decisions/adr-037-physical-identity-and-hardware-inventory-in-netbox)

## Overview

DokuLab is one house network with a small Proxmox cluster, a NAS and a router, described in this repository and
rebuilt one piece at a time ([ADR-001](/docs/decisions/adr-001-rolling-infrastructure-rebuild)). Git says what should
exist. OpenTofu creates the guests, Ansible configures them, Argo CD runs the applications on k3s.

One rule shapes the layout: **what is needed to repair a layer does not run on that layer.** The secret store, sign-on,
monitoring, DNS, the database and the edge proxies therefore run outside k3s.

This page describes the system. What is being worked on now is in the [handoff](/docs/handoff).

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
| Physical installation | network boot, then the official Proxmox VE installer | `doku_proxmox_bootstrap`, one approval per machine | [ADR-036](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in) |
| Hypervisors | cluster `doku-lab` and standalone hosts | Proxmox VE | [ADR-010](/docs/decisions/adr-010-new-proxmox-cluster-on-pve-management) |
| Guests | virtual machines and containers | OpenTofu creates, Ansible configures | [ADR-003](/docs/decisions/adr-003-opentofu-for-new-infrastructure) |
| Services outside k3s | what repairs the cluster or must survive its outage, one guest each | OpenTofu and Ansible | [ADR-020](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) |
| Applications | everything else, on k3s, one replica each for now | Argo CD, from `services/` | [ADR-011](/docs/decisions/adr-011-k3s-first-argocd-headlamp) |
| Databases | PostgreSQL with Patroni, three members, one address | Ansible | [ADR-015](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) |
| k3s volumes | NFS from `storage-01`, on NVMe; never from TrueNAS | OpenTofu, Ansible, CSI | [ADR-012](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) |
| Objects | S3 buckets in Garage, on TrueNAS | `services/garage/buckets.yaml` | [ADR-023](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) |
| Secrets | Phase; an encrypted recovery bundle for the bootstrap paths | `scripts/secrets.py` | [ADR-004](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) |
| Sign-on | Authentik; every service keeps a local administrator | applications in Git, people in Authentik | [ADR-017](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) |
| Names and entry | AdGuard Home pair; Traefik in k3s for its applications, the edge pair for everything else | Ansible, Argo CD | [ADR-020](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) |
| Inventory and addresses | NetBox: physical devices, addresses, hardware | Git, people and discovery, field by field | [ADR-016](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f), [ADR-034](/docs/decisions/adr-034-field-level-ownership-of-physical-infrastructure-data), [ADR-037](/docs/decisions/adr-037-physical-identity-and-hardware-inventory-in-netbox) |
| Source and CI | Forgejo, on TrueNAS; validation runners hold no infrastructure credential | Git | [ADR-014](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner), [ADR-025](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general) |
| Monitoring | VictoriaMetrics, Loki, Grafana, alerts | Ansible; agents on every guest | [ADR-020](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) |
| Backups | Proxmox Backup Server and `backup-pool`, on TrueNAS | [backup and recovery](/docs/architecture/backup-and-recovery) | [ADR-024](/docs/decisions/adr-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien) |
| Work and forms | OpenProject holds the backlog; Windmill runs forms and schedules and is never required | the operator and the lead | [ADR-030](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g), [ADR-005](/docs/decisions/adr-005-windmill-service-catalog) |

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
DNS and k3s, then the applications ([details](/docs/architecture/backup-and-recovery#key-flows)).

### Physical hosts: from the network to the inventory

One path for every host ([ADR-036](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in),
[ADR-037](/docs/decisions/adr-037-physical-identity-and-hardware-inventory-in-netbox)):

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
the same plan and checks. How to run it: [network provisioning](/docs/guides/network-provisioning).

### Repository layout

Infrastructure code keeps the `terraform/` tree: new roots are OpenTofu roots under
`terraform/stacks/<host>-<purpose>/` calling the shared modules
([shared building blocks](/docs/guides/shared-building-blocks)); legacy roots stay on Terraform
until migrated ([ADR-007](/docs/decisions/adr-007-archive-legacy-workflow-keep-live-roots)).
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
  ([procedure](/docs/guides/network-provisioning)) → verified as a standalone host. Joining the cluster, if it is meant to, is a
  separate approved operation.

## Constraints

- No apply/destroy, reinstall, cluster, storage, network, firewall or credential change without
  explicit operator approval of that operation.
- Never destroy an original workload or its data before the replacement works.
- Single-host storage is never labelled HA; no Ceph on too few nodes.
- Validation runners receive no infrastructure credentials.
- Verify licences and self-hosting support (Phase, operators, charts) when their milestone starts.
