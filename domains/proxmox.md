---
title: Proxmox hosts and cluster
description: 'Domain: The hypervisor hosts, the doku-lab cluster and its guests.'
published: true
tags:
- domain
editor: markdown
---

# Proxmox hosts and cluster

> The hypervisor hosts, the doku-lab cluster and its guests. Documents whose front matter names one of: `bpg-proxmox`, `capacity`, `cloud-init`, `corosync`, `disposable-vm`, `guests`, `hardware`, `lxc`, `placement`, `proxmox`, `pve-compute`, `pve-core`, `pve-infra`, `pve-lab`, `pve-management`, `qdevice`, `quorum`. [All domains](/domains)

| Document | Type | Status | Summary |
|----------|------|--------|---------|
| [Infrastructure map](/docs/hubs/infrastructure-map) | map | current | Hosts, guests and how they are wired: which machine runs what, with its size and address. |
| [bpg/proxmox 0.112.0: NFS storage, download_file and datastores](/docs/reference/external/bpg-proxmox-0-112-shared-nfs-storage-and-download-file) | api-reference | current | proxmox_storage_nfs, proxmox_download_file and proxmox_datastores in provider 0.112.0, their replacement and checksum behaviour, mock limits, and the Proxmox privileges they need |
| [Target homelab platform architecture](/docs/architecture/platform) | architecture | current | Layers and owners of the rebuilt homelab: Proxmox cluster, k3s, Headlamp, external NVMe storage via CSI, PostgreSQL/Patroni, Phase, Argo CD, Windmill, runner; TrueNAS for backups. |
| [ADR-002: pve-management as a standalone host](/docs/decisions/adr-002-pve-management-standalone-host) | decision | superseded | The fresh Proxmox host pve-management stays outside the compute cluster and runs only management VMs (IaC toolchain, runner, later Windmill/Phase). |
| [ADR-009: Management VM as a GNOME admin workstation](/docs/decisions/adr-009-management-vm-gnome-admin-workstation) | decision | accepted | mgmt-control-01 is a GNOME admin workstation (Ubuntu 26.04, 8 vCPU host type, 10 GiB, 120 GiB) with RDP remote login, the IaC toolchain, Claude Code and Codex. |
| [ADR-010: New Proxmox cluster founded on pve-management](/docs/decisions/adr-010-new-proxmox-cluster-on-pve-management) | decision | accepted | pve-management founds the new Proxmox cluster; the emptied pve-core joins first, every reclaimed host follows by the same repeatable process. Supersedes ADR-002. |
| [ADR-018 — NetBox holds the physical inventory: Git says what a device is, machines report their hardware, people place it](/docs/decisions/adr-018-netbox-holds-the-physical-inventory-git-says-what-a-device-i) | decision | accepted | Device identity comes from inventory.yaml, hardware and cabling from what hosts and the switch report, placement stays with people in NetBox; diagram plugins are installed on a volume. |
| [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) | decision | accepted | Phase, observability, Forgejo, Authentik and Vaultwarden move to one guest each on Proxmox; an edge proxy pair with a shared address fronts every name outside k3s; Traefik in k3s keeps the names of k… |
| [ADR-024: Proxmox Backup Server on TrueNAS, client-side encryption, the cluster side as a controlled operation](/docs/decisions/adr-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien) | decision | accepted | PBS 4.2 VM on TrueNAS, datastore on backup-pool; client-side encryption with independently recoverable keys (master key on paper and in the bundle's companion) and jobs created only after a verified… |
| [ADR-025: CI execution architecture](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general) | decision | proposed | Fork-reachable registrations on pool runners; ci-runner-01 trusted, publication off by default; label validation; node by memory preflight; egress rule an open decision. |
| [Current handoff and next steps](/docs/handoff) | guide | current | Read first in a new session: what exists, where the state lives, how to work from mgmt-control-01, the current and next task. |
| [Disposable VM](/docs/guides/disposable-vm) | guide | current | How make disposable-vm-up\|down\|list\|check claim a NetBox slot, plan and guard one VM, apply, configure and verify it, and remove it again; exit codes, state, guards and recovery. |
| [Media services on pve-infra](/docs/guides/media-stack) | guide | current | What runs where, how a request travels, how the NAS is protected, and how to operate, test, back up and restore the media services. |
| [Proxmox Backup Server on TrueNAS](/docs/guides/proxmox-backup-server-on-truenas-install-configure-register) | guide | current | How the PBS VM on TrueNAS is built from the repository (VM file, unattended ISO, role pbs), its clients and their encryption keys, registered on doku-lab as a controlled operation, monitored, capacit… |
| [Proxmox installation media on the shared storage `media`](/docs/guides/proxmox-installation-media) | guide | current | The NFS storage media on the NAS holds every ISO, template and import image once; registration, privileges, adding and retiring images, audit, NAS outages, the lead's checklist |
| [Legacy homelab inventory](/docs/investigations/legacy-inventory) | investigation | needs-review | Legacy hosts, guests, services and local Terraform states, with retired hosts, stale state and endpoint hazards; starting point for the M000 live inventory. |
| [New Proxmox cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) | investigation | current | Authoritative read-only audit of the new doku-lab cluster (pve-management, pve-core, pve-infra, new pve-lab .16): membership, hardware, NVMe, network, guests, capacity, placement. |
| [Performance audit, baseline and Cilium adoption plan (2026-12-01)](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12) | investigation | current | Measured audit of hosts, Proxmox, network, storage, PostgreSQL, k3s and monitoring on 2026-12-01: findings by severity, the performance baseline to compare against, and the plan to replace Flannel wi… |
| [pve-management bootstrap — readiness and implementation plan](/docs/investigations/pve-management-bootstrap) | investigation | current | Readiness, exact API privileges, SSH/TLS/state decisions, proposed VM values and the next step for provisioning mgmt-control-01 on pve-management; nothing applied. |
| [Bursts of full-size frames are lost on the way into the Intel I219 hosts](/docs/issues/bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte) | known-issue | open | pve-management's Intel I219 port loses 3-7 % of back-to-back full-size frames it receives; a new cable changed nothing (2026-12-02); next step another adapter |
| [homelab-iac — project vision and overview](/docs/project-overview) | overview | current | Authoritative vision, rolling-rebuild strategy, target stack and roadmap M000-M012, current status, confirmed decisions vs pending technical choices; read first. |
| [Infrastructure inventory](/docs/reference/infrastructure-inventory) | reference | current | Devices, cabling, networks, addresses and virtual machines of the homelab, generated from NetBox: change NetBox or services/netbox/inventory.yaml, not this page. |
