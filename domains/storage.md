---
title: TrueNAS and storage
description: 'Domain: TrueNAS, the NVMe and Ceph storage and how volumes reach the cluster.'
published: true
tags:
- domain
editor: markdown
---

# TrueNAS and storage

> TrueNAS, the NVMe and Ceph storage and how volumes reach the cluster. Documents whose front matter names one of: `ceph`, `cephfs`, `csi`, `fio`, `nvme`, `rbd`, `storage`, `storageclass`, `truenas`. [All domains](/domains)

| Document | Type | Status | Summary |
|----------|------|--------|---------|
| [bpg/proxmox 0.112.0: NFS storage, download_file and datastores](/docs/reference/external/bpg-proxmox-0-112-shared-nfs-storage-and-download-file) | api-reference | current | proxmox_storage_nfs, proxmox_download_file and proxmox_datastores in provider 0.112.0, their replacement and checksum behaviour, mock limits, and the Proxmox privileges they need |
| [Garage v2 admin API](/docs/reference/external/garage-v2-admin-api) | api-reference | current | Garage v2.6.0 admin API v2 endpoints, auth, layout, buckets, keys, metrics and health as TASK-068 uses them; the TrueNAS catalog app's configuration |
| [Proxmox VE 9: an NFS storage whose server stops answering](/docs/reference/external/proxmox-ve-9-nfs-storage-with-an-unresponsive-server) | api-reference | current | Where Proxmox's storage code waits on a hard NFS mount whose server stalls or is unreachable, what create-subdirs and the nfs(5) options change; read in the source |
| [TrueNAS 25.10 periodic snapshot and replication tasks](/docs/reference/external/truenas-25-10-periodic-snapshot-and-replication-tasks) | api-reference | current | TrueNAS 25.10 snapshot task, replication and cron job API; zettarepl's receive and retention; the options and the guard that keep a local replica safe |
| [TrueNAS 25.10.7 API: boot pool, apps pool and firmware entries](/docs/reference/external/truenas-25-10-7-api-boot-pool-apps-pool-and-firmware-entries) | api-reference | current | Observed behaviour of boot.attach, boot.detach, boot.get_state, app.update, docker.update and filesystem.get on TrueNAS 25.10.7 (2026-12-06/07) |
| [TrueNAS 25.10.7 virtual machine API](/docs/reference/external/truenas-25-10-7-virtual-machine-api) | api-reference | current | The vm.* methods scripts/truenas-vms.py calls on TrueNAS 25.10.7, and what the live system showed: a disk's serial is read-only after creation, a display needs a password, libvirt starts on first use |
| [Target homelab platform architecture](/docs/architecture/platform) | architecture | current | Layers and owners of the rebuilt homelab: Proxmox cluster, k3s, Headlamp, external NVMe storage via CSI, PostgreSQL/Patroni, Phase, Argo CD, Windmill, runner; TrueNAS for backups. |
| [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) | decision | accepted | PVCs come through CSI from NVMe-backed storage outside k3s on the physical hosts; TrueNAS only receives backups; Ceph (RBD, CephFS) is the future distributed layer. |
| [ADR-024: Proxmox Backup Server on TrueNAS, client-side encryption, the cluster side as a controlled operation](/docs/decisions/adr-024-backups-go-to-proxmox-backup-server-on-truenas-without-clien) | decision | accepted | PBS 4.2 VM on TrueNAS, datastore on backup-pool; client-side encryption with independently recoverable keys (master key on paper and in the bundle's companion) and jobs created only after a verified… |
| [Forgejo backup](/docs/guides/forgejo-backup) | guide | current | What of Forgejo is copied to backup-pool and how (three replications, a daily pg_dump), its budget and alerts, the inventory, and make forgejo-restore-exercise |
| [Garage](/docs/guides/garage) | guide | current | The central S3 service on TrueNAS: administration interface behind Authentik, deployment, consumers, ZFS snapshots and replica, restore exercise, recovery, addressing style |
| [Media services (parked)](/docs/guides/media-stack) | guide | current | Parked since 2026-12-30 and how to un-park; what runs where, how a request travels from Seerr to the real library, what of the NAS is writable and why, the recycling bin, and how to operate, test, ba… |
| [Proxmox Backup Server on TrueNAS](/docs/guides/proxmox-backup-server-on-truenas-install-configure-register) | guide | current | How the PBS VM on TrueNAS is built from the repository (VM file, unattended ISO, role pbs), its clients and their encryption keys, registered on doku-lab as a controlled operation, monitored, capacit… |
| [Proxmox hosts](/docs/guides/proxmox-hosts) | guide | current | Which storage a new guest uses on each node of doku-lab, the disks behind them, and the headless boot setting of pve-core |
| [Proxmox installation media on the shared storage `media`](/docs/guides/proxmox-installation-media) | guide | current | The NFS storage media on the NAS holds every ISO, template and import image once; registration, privileges, adding and retiring images, audit, NAS outages, the lead's checklist |
| [New Proxmox cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) | investigation | current | Authoritative read-only audit of the new doku-lab cluster (pve-management, pve-core, pve-infra, new pve-lab .16): membership, hardware, NVMe, network, guests, capacity, placement. |
| [Performance audit, baseline and Cilium adoption plan (2026-12-01)](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12) | investigation | current | Measured audit of hosts, Proxmox, network, storage, PostgreSQL, k3s and monitoring on 2026-12-01: findings by severity, the performance baseline to compare against, and the plan to replace Flannel wi… |
| [Pre-merge validation of integration and recovery scripts against realistic environments (lesson of #819)](/docs/investigations/pre-merge-validation-of-integration-and-recovery-scripts-aga) | investigation | current | Why #819 took eleven live runs, what each pre-merge validation option would have caught and what it costs the four boundaries; recommends a read-only survey and fixture first |
| [Helm charts and TrueNAS apps: bundled data services and external-service settings](/docs/reference/external/helm-charts-and-truenas-apps-bundled-data-services) | library-reference | current | Chart values that switch on bundled databases, caches, brokers and object stores, their defaults and external settings; what the TrueNAS apps and Phase bundle. |
| [homelab-iac — project vision and overview](/docs/project-overview) | overview | current | Authoritative vision, rolling-rebuild strategy, target stack and roadmap M000-M012, current status, confirmed decisions vs pending technical choices; read first. |
