---
title: Target homelab platform architecture
description: 'Layers and owners of the rebuilt homelab: Proxmox cluster, k3s, Headlamp, external NVMe storage via CSI, PostgreSQL/Patroni, Phase, Argo CD, Windmill, runner; TrueNAS for backups.'
published: true
tags:
- architecture
- current
- platform
- rebuild
editor: markdown
date: '2026-12-31T00:00:00.000Z'
dateCreated: '2026-11-12T00:00:00.000Z'
---

# Target homelab platform architecture

> **ID:** ARCH-platform · **Type:** architecture · **Status:** current · **Updated:** 2026-12-31 · **Source:** Homelab/homelab-iac · commit [b0b6f5879363](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/b0b6f58793638264b8ab8eb1af6a09b4920bb721/docs/architecture/platform.md) · `docs/architecture/platform.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/architecture/platform.md)
>
> **Related:** [homelab-iac — project vision and overview](/docs/project-overview) · [Legacy homelab inventory](/docs/investigations/legacy-inventory) · [New Proxmox cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) · [Current handoff and next steps](/docs/handoff) · [ADR-001: Rolling infrastructure rebuild](/docs/decisions/adr-001-rolling-infrastructure-rebuild) · [ADR-003: OpenTofu for new infrastructure](/docs/decisions/adr-003-opentofu-for-new-infrastructure) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [ADR-005: Windmill over a versioned service catalog](/docs/decisions/adr-005-windmill-service-catalog) · [ADR-007: Archive the legacy workflow, keep live roots](/docs/decisions/adr-007-archive-legacy-workflow-keep-live-roots) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [ADR-009: Management VM as a GNOME admin workstation](/docs/decisions/adr-009-management-vm-gnome-admin-workstation) · [ADR-010: New Proxmox cluster founded on pve-management](/docs/decisions/adr-010-new-proxmox-cluster-on-pve-management) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [ADR-013: Central PostgreSQL with Patroni](/docs/decisions/adr-013-central-postgresql-patroni) · [ADR-014: Dedicated Forgejo deployment runner](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner)

## Overview

The homelab is rebuilt as a reproducible platform declared in this repository. The rebuild is
**rolling** ([ADR-001](/docs/decisions/adr-001-rolling-infrastructure-rebuild)): the existing
infrastructure builds its replacement, services move one at a time, and reclaimed hardware is
reinstalled and joins the new cluster.

**Proxmox → k3s → Headlamp → external NVMe-backed storage / CSI → PostgreSQL + Patroni → Phase →
Argo CD + Windmill → applications.**

This document is the target. Deployed state is in milestone and task evidence; the legacy estate is
in [INV-legacy-inventory](/docs/investigations/legacy-inventory); the current step is in the
[handoff](/docs/handoff).

## Structure

::block-diagram
```mermaid
flowchart TB
  subgraph phys["New Proxmox cluster doku-lab (ADR-010)"]
    pm["pve-management .10<br/>workstation"]
    pc["pve-core .11<br/>1 TB NVMe, bootstrap runner, k3s-server-02"]
    pi["pve-infra .12<br/>left 2026-12-30, off (#1115)"]
    pl["pve-lab .16<br/>512 GB NVMe, k3s-server-01 and -03"]
    px["pve-compute (future)<br/>old .14 reinstalled"]
  end
  old["Old environment<br/>pve-lab .14 (legacy services)"]
  subgraph store["External storage layer (ADR-012)"]
    s1["initial NVMe-backed service<br/>outside k3s"]
    ceph["future Ceph RBD / CephFS"]
  end
  subgraph k8s["k3s compute (ADR-011)"]
    csi["CSI drivers → StorageClasses → PVCs"]
    pg["PostgreSQL + Patroni, 3 VMs outside k3s (ADR-015)"]
    apps["Phase, Windmill, Authentik, applications"]
    argo["Argo CD"]
    hl["Headlamp"]
  end
  ws["agent-compute-01<br/>headless workstation (since 2026-12-20)"]
  fj["Forgejo + dedicated runner (ADR-014)"]
  nas["TrueNAS SCALE<br/>backup destination only"]
  pc --- s1
  pl --- s1
  old -. rolling migration M010 .-> phys
  px -.-> ceph
  s1 --> csi
  ceph -.-> csi
  csi --> pg
  csi --> apps
  pg --> apps
  fj --> argo
  argo --> apps
  ws --> fj
  ws --> hl
  s1 -. backups .-> nas
  pg -. database backups .-> nas
  apps -. application backups .-> nas
```
::

### Layers and owners

Each layer has one owner; a tool never writes objects another layer owns.

| # | Layer | Technology | Owns | Never does |
|---|-------|------------|------|------------|
| 1 | Physical infrastructure | Proxmox VE cluster on `pve-management`, `pve-core`, reclaimed hosts ([ADR-010](/docs/decisions/adr-010-new-proxmox-cluster-on-pve-management)) | Compute, local NVMe, bridges | Application stacks or ad-hoc NFS exports on hypervisors |
| — | Provisioning / OS config | OpenTofu `bpg/proxmox` ([ADR-003](/docs/decisions/adr-003-opentofu-for-new-infrastructure)) / Ansible | VMs, disks, NICs / packages, users, k3s install | App topology |
| 2 | Kubernetes compute | k3s, embedded etcd ([ADR-011](/docs/decisions/adr-011-k3s-first-argocd-headlamp)) | Workload scheduling | Hold persistent data on its VM disks |
| 3 | Persistent storage | NVMe-backed service external to k3s; Ceph later ([ADR-012](/docs/decisions/adr-012-external-nvme-storage-truenas-backups)) | Volumes, their failure domain | Depend on the k3s cluster it serves |
| 4 | CSI integration | CSI driver of the chosen backend; StorageClasses (`nvme-block`, `nvme-shared`, later `ceph-rbd`, `cephfs`) | Dynamic PVC provisioning | Exist for a backend that does not support it |
| 5 | Central database | PostgreSQL 18 + Patroni on three VMs outside k3s, virtual IP 192.168.0.60 ([ADR-015](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s), [ADR-013](/docs/decisions/adr-013-central-postgresql-patroni)) | Per-application databases, roles, replication; the default for every application's database ([ADR-023](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage), [data services](/docs/architecture/data-services)) | Bootstrap k3s, store data on TrueNAS |
| 6 | Applications | Phase ([ADR-004](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap)), Windmill, Authentik, migrated services; Compose only for bootstrap exceptions | Their configuration | — |
| 7 | Management tools | Headlamp (UI), Argo CD (GitOps), Windmill (workflows, [ADR-005](/docs/decisions/adr-005-windmill-service-catalog)), Forgejo + dedicated runner ([ADR-014](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner)), workstation `agent-compute-01` (before it `mgmt-control-01`, [ADR-009](/docs/decisions/adr-009-management-vm-gnome-admin-workstation)) | Inspect / reconcile / automate / execute | Duplicate each other or OpenTofu/Ansible |
| — | Inventory and IPAM | NetBox on k3s ([ADR-016](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f)); `scripts/netbox-sync.py` | The list of machines, hosts, addresses and ranges; what a person validated | Sit in the bootstrap path, hold credentials, write to Git or Proxmox |
| 8 | Backup storage | TrueNAS SCALE (and PBS for guests: a VM on TrueNAS, [guide](/docs/guides/proxmox-backup-server-on-truenas-install-configure-register), [ADR-024](/docs/decisions/adr-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien)) | Storage, VM, database and application backups | Provide live PVCs (no TrueNAS CSI/NFS/iSCSI for applications) |
| — | Edge, identity, observability | Caddy and/or ingress, AdGuard Home, pfSense; Authentik on k3s ([ADR-017](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in)); VictoriaMetrics, Loki, Grafana | HTTPS, DNS, routing; single sign-on (applications and groups from Git, people in Authentik); metrics, logs, alerts | Sit in the bootstrap path; replace a service's local administrator |

Secrets: Phase since 2026-11-18 (M008), with an age-encrypted recovery bundle for the bootstrap paths.

Inventory data has one authority per kind (ADR-016): Git for what the OpenTofu roots define, NetBox for
physical devices and for everything a person validated, the Proxmox API for what is merely observed.

### Hosts

Verified facts: [INV-new-proxmox-cluster-inventory](/docs/investigations/new-proxmox-cluster-inventory) (a snapshot of
2026-11-16 with four nodes; since 2026-11-24 the cluster has five: `pve-compute` .14 joined, as the table shows).

| Host | Now | Target |
|------|-----|--------|
| `pve-management` 192.168.0.10 | New cluster; i5-10500T, 32 GB; guests on `mgmt-vms` (thin pool on `vg_mgmt_vms`) | Management node: since 2026-12-30 `infra-observability-01` (VM 355) for a while (#1101; [handoff](/docs/handoff)); since 2026-12-14/15 the secret store `mgmt-secrets-01` (VM 308), the password manager `mgmt-vault-01` (CT 309) and k3s server `k3s-server-01` (VM 310, .40; the ingress and API answer on the shared address .45, whichever server holds it), moved from `pve-compute` (WP #594). Its network port loses inbound frames ([known issue](/docs/issues/bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte)): no application workload prefers `k3s-server-01` meanwhile |
| `pve-core` 192.168.0.11 | New cluster; i7-11700, 32 GB, 256 GB NVMe for Proxmox and 1 TB NVMe for the guests (`core-vms`, since 2026-12-06), a 25 Gb SFP28 card | PostgreSQL member `pg-01` (VM 361, M007), k3s server `k3s-server-02` (VM 311, .41), Authentik `infra-identity-01` (VM 354, since 2026-12-12), LAN DNS `dns-01` (VM 370, AdGuard Home, primary of the LAN's DNS address), a Tailscale router; since 2026-12-30 (#1101) `home-assistant-01` (VM 390) and the six media containers, parked: stopped, `onboot` 0, not started before the operator chooses their node (#1099; [guide](/docs/guides/media-stack)) |
| `pve-rack` 192.168.0.12 (the former `pve-infra`) | Out of the cluster since 2026-12-30; same machine and NetBox record, renamed on 2027-01-01, status planned; N5095A, 16 GB, one 256 GB SATA SSD | To be installed over the network, standalone permanently (#1189, [ADR-036](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in)). No guest since 2026-12-30: its ten guests moved before it leaves the cluster (#1100, #1101): `infra-observability-01` to `pve-management`, `home-assistant-01` and the six media containers (parked) to `pve-core`, `infra-edge-01` and `ts-router-02` to `pve-compute`. It held the media services from 2026-11-27, with the node's graphics device and the NAS mounted read-only ([guide](/docs/guides/media-stack)) |
| `pve-lab` 192.168.0.16 | New cluster; Ryzen 7 6800H, 32 GB DDR5, 512 GB NVMe, 2.5 GbE. **A buffer** (the operator, 2026-12-12): experiments and extra redundancy, no service the platform cannot lose; SSH is its only remote access | k3s server `k3s-server-03` (VM 312, .42, until a new machine replaces it); PostgreSQL member `pg-03` (VM 363, lowest failover priority, since 2026-12-12); `dns-02` (VM 371, .71), the standby of the LAN's DNS address; the disposable slots. The pool runner `ci-runner-02` (VM 304, .34, ADR-025) goes to the node the memory preflight accepts; by the repository's figures pve-lab has no room for it beside the slots |
| `pve-compute` 192.168.0.14 | New cluster since 2026-11-24 (the old environment's host, renamed); Ryzen 9 9950X3D, 32 GB, 256 GB NVMe for Proxmox (since 2026-12-06) and 2 TB NVMe for the guests (`lab-vms`), 10 Gb | The heavy work: since 2026-12-30 `infra-edge-01` (CT 372) and `ts-router-02` (CT 307) (#1101); both runners (`deploy-runner-01` VM 302, `ci-runner-01` VM 303, the trusted CI runner of ADR-025), PostgreSQL member `pg-02` (VM 362, since 2026-12-12), shared storage `storage-01` (VM 350, NFS for k3s user data, disks on the 2 TB NVMe, storage `lab-vms`); the merge gate's validation guest `validation-01` (VM 305, .35, 12 vCPUs, 3500 MiB by default, at least 2560; root `terraform/stacks/validation-guest`, not applied yet): the lead runs the gate's steps units there over SSH, no credential on it, no Forgejo runner ([guide](/docs/guides/validation-guest), TASK-118); the operator workstation `agent-compute-01` (VM 300, .30, headless, since 2026-12-20; [guide](/docs/guides/agent-compute)); the operator's stopped desktop VMs (501–503, 700, 701) |
| `pve-k8s-01/02` | Legacy | Reclaimed after migration |
| TrueNAS SCALE | Serves Forgejo and datasets | Backup destination; current apps stay until replaced |

One host is named `pve-lab` (.16) since the old one was renamed `pve-compute` on 2026-11-24; always use the IP, the
node names' DNS answers are not recorded (the [handoff](/docs/handoff) says what to read). Four nodes since
`pve-infra` left on 2026-12-30 (#1115), four votes, quorum 3, so one node may fail until `pve-k3s-01` joins (five
votes before, 5 of 5 read by the lead with `pvecm status` on 2026-12-07); one
corosync link and one SSD per node mean no physical HA is claimed (M011).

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
Helm values reconciled by Argo CD in a directory chosen in M004/M009.

### State

OpenTofu state is local on the operator workstation (`agent-compute-01` since 2026-12-20, `mgmt-control-01` before), one writer at a time, never
in Git. A shared backend is decided only when the dedicated runner must apply (TASK-010, M003).

## Key flows

- **New service:** define the deployment (manifests or Helm values) → Argo CD reconciles it on k3s →
  PVCs from the external NVMe-backed StorageClass → database and role on the central PostgreSQL →
  secrets from Phase (Infisical until then) → ingress/DNS → health check. Windmill may trigger the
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
- **Reclaim a host:** confirm it is empty → guard legacy roots → reinstall Proxmox → join the cluster
  → add k3s and storage capacity.

## Constraints

- No apply/destroy, reinstall, cluster, storage, network, firewall or credential change without
  explicit operator approval of that operation.
- Never destroy an original workload or its data before the replacement works.
- Single-host storage is never labelled HA; no Ceph on too few nodes.
- Validation CI receives no infrastructure credentials; CT301 stays validation-only.
- Verify licences and self-hosting support (Phase, operators, charts) when their milestone starts.
