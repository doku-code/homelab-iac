---
title: Infrastructure map
description: 'Hosts, guests and how they are wired: which machine runs what, with its size and address.'
published: true
tags:
- guide
- current
- map
- infrastructure
- proxmox
editor: markdown
date: '2026-11-25T00:00:00.000Z'
dateCreated: '2026-11-25T00:00:00.000Z'
---

# Infrastructure map

> **ID:** GUIDE-map-infrastructure · **Type:** guide · **Status:** current · **Updated:** 2026-11-25 · **Source:** Homelab/homelab-iac · commit [a0fbd7422437](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/a0fbd74224377bdd48d44b9de830f6e33cf56634/docs/hubs/infrastructure-map.md) · `docs/hubs/infrastructure-map.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/hubs/infrastructure-map.md)
>
> **Related:** [Infrastructure inventory](/docs/reference/infrastructure-inventory) · [Target homelab platform architecture](/docs/architecture/platform) · [ADR-010: New Proxmox cluster founded on pve-management](/docs/decisions/adr-010-new-proxmox-cluster-on-pve-management) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f)

The picture and the tables below come from the [infrastructure inventory](/docs/reference/infrastructure-inventory),
which `make netbox-docs` writes from NetBox; NetBox itself follows the cluster every 15 minutes. A guest that was
moved shows on its new host here after the next `make netbox-docs`.

<!-- map:infrastructure-diagram:start -->
::block-diagram
```mermaid
flowchart TB
  access_point["access-point · 192.168.0.2<br/>Access point"]
  pfsense["pfsense · 192.168.0.1<br/>Router"]
  subgraph pve_compute["pve-compute · 192.168.0.14"]
    deploy_runner_01["deploy-runner-01<br/>Deployment runner"]
    ci_runner_01["ci-runner-01<br/>CI runner"]
    mgmt_secrets_01["mgmt-secrets-01<br/>Secret store"]
    mgmt_vault_01["mgmt-vault-01<br/>Password manager"]
    k3s_server_01["k3s-server-01<br/>k3s server"]
    storage_01["storage-01<br/>Storage"]
    pg_03["pg-03<br/>PostgreSQL"]
  end
  subgraph pve_core["pve-core · 192.168.0.11"]
    ts_router_01["ts-router-01<br/>Tailscale router"]
    k3s_server_02["k3s-server-02<br/>k3s server"]
    pg_01["pg-01<br/>PostgreSQL"]
    dns_01["dns-01<br/>DNS"]
    infra_edge_02["infra-edge-02<br/>Edge proxy"]
  end
  subgraph pve_infra["pve-infra · 192.168.0.12"]
    infra_edge_01["infra-edge-01<br/>Edge proxy"]
    jellyfin["jellyfin<br/>Media"]
    seerr["seerr<br/>Media"]
    radarr["radarr<br/>Media"]
    sonarr["sonarr<br/>Media"]
    prowlarr["prowlarr<br/>Media"]
  end
  subgraph pve_lab["pve-lab · 192.168.0.16"]
    k3s_server_03["k3s-server-03<br/>k3s server"]
    infra_identity_01["infra-identity-01<br/>Single sign-on"]
    pg_02["pg-02<br/>PostgreSQL"]
    dns_02["dns-02<br/>DNS"]
    lab_disp_01["lab-disp-01<br/>Disposable VM"]
  end
  subgraph pve_management["pve-management · 192.168.0.10"]
    mgmt_control_01["mgmt-control-01<br/>Admin workstation"]
    ts_router_02["ts-router-02<br/>Tailscale router"]
    infra_observability_01["infra-observability-01<br/>Observability"]
    home_assistant_01["home-assistant-01<br/>Home automation"]
  end
  switch["switch · 192.168.0.3<br/>Switch"]
  subgraph truenas["truenas · 192.168.0.13"]
    pbs["pbs<br/>Backup server"]
  end
  switch --- access_point
  switch --- pfsense
  switch --- pve_compute
  switch --- pve_core
  switch --- pve_core
  switch --- pve_infra
  switch --- pve_lab
  switch --- pve_management
  switch --- truenas
```
::
<!-- map:infrastructure-diagram:end -->

## Devices

<!-- map:hosts:start -->
| Device | Role | Model | Address | Guests of the platform | Notes |
|---|---|---|---|---|---|
| `access-point` | Access point | TP-Link EAP720 | 192.168.0.2 |  | Wi-Fi access point, managed on its own web interface |
| `pfsense` | Router | Lenovo ThinkCentre M75q Gen 2 | 192.168.0.1 |  | AMD Ryzen 3, 8 GB RAM. pfSense, LAN gateway and DHCP; never changed or signed in to by automation |
| `pve-compute` | Hypervisor | Custom build Tower, ASUS mainboard, Ryzen 9 9950X3D | 192.168.0.14 | deploy-runner-01, ci-runner-01, mgmt-secrets-01, mgmt-vault-01, k3s-server-01, storage-01, pg-03 | AMD Ryzen 9 9950X3D, 32 threads, 30 GB usable RAM, 256 GB NVMe for Proxmox (since 2026-12-06) and 2 TB NVMe for the guests (storage lab-vms). The old environment until 2026-11-24 (then named pve-lab) |
| `pve-core` | Hypervisor | Lenovo ThinkStation P350 Tiny | 192.168.0.11 | ts-router-01, k3s-server-02, pg-01, dns-01, infra-edge-02 | Intel Core i7-11700, 32 GB RAM, 256 GB NVMe for Proxmox and 1 TB NVMe for the guests (storage core-vms, since 2026-12-06), a 25 Gb SFP28 card |
| `pve-infra` | Hypervisor | Beelink Mini S | 192.168.0.12 | infra-edge-01, jellyfin, seerr, radarr, sonarr, prowlarr | Intel Celeron N5095A, 8 GB RAM, 256 GB SATA SSD |
| `pve-lab` | Hypervisor | ORIGIMAGIC Nebula Series | 192.168.0.16 | k3s-server-03, infra-identity-01, pg-02, dns-02, lab-disp-01 | AMD Ryzen 7 6800H, 28 GB usable RAM, 512 GB NVMe |
| `pve-management` | Hypervisor | Lenovo ThinkCentre M90q | 192.168.0.10 | mgmt-control-01, ts-router-02, infra-observability-01, home-assistant-01 | Intel Core i5-10500T, 32 GB RAM, 256 GB NVMe; hosts the admin workstation (ADR-002) |
| `switch` | Switch | QNAP QSW-M3216R-8S8T | 192.168.0.3 |  | Core switch; every Proxmox host of doku-lab is plugged into it |
| `truenas` | NAS | Custom build NAS, ASRock N100M mainboard | 192.168.0.13 | pbs | TrueNAS: Forgejo, Nextcloud, Plex, qBittorrent, Garage, the PBS VM. Pools: tank (2 x 8 TB mirror), fast-pool (1 TB NVMe), fastpool (1 TB USB SSD), backup-pool (1 TB USB), boot-pool (180 GB SATA SSD) |
<!-- map:hosts:end -->

`pve-lab` is the holding node: guests of a host under maintenance are parked there, experiments run there, and the
other hosts are kept as stable as possible. `pve-management` hosts the operator workstation and stays apart
([ADR-002](/docs/decisions/adr-002-pve-management-standalone-host)).

## Guests of the platform

<!-- map:guests:start -->
| Guest | VMID | Host | Role | Address | vCPU | Memory | Disk | Status | Defined by |
|---|---|---|---|---|---|---|---|---|---|
| `mgmt-control-01` | 100 | pve-management | Admin workstation | 192.168.0.39 | 12 | 10 GB | 120 GB | Active | [`terraform/stacks/pve-management-control`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/pve-management-control/) |
| `deploy-runner-01` | 302 | pve-compute | Deployment runner | 192.168.0.32 | 6 | 4 GB | 24 GB | Active | [`terraform/stacks/deploy-runner`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/deploy-runner/) |
| `ci-runner-01` | 303 | pve-compute | CI runner | 192.168.0.33 | 4 | 6 GB | 48 GB | Active | [`terraform/stacks/ci-runner`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/ci-runner/) |
| `ts-router-01` | 306 | pve-core | Tailscale router | 192.168.0.36 | 1 | 0.5 GB | 8 GB | Active | Tailscale subnet router for the LAN (ansible/playbooks/configure-tailscale-routers.yml); container moved from the old host on 2026-11-21, not defined by a root yet |
| `ts-router-02` | 307 | pve-management | Tailscale router | 192.168.0.37 | 1 | 0.5 GB | 8 GB | Active | Tailscale subnet router for the LAN (ansible/playbooks/configure-tailscale-routers.yml); container moved from the old host on 2026-11-21, not defined by a root yet |
| `mgmt-secrets-01` | 308 | pve-compute | Secret store | 192.168.0.38 | 2 | 4 GB | 20 GB | Active | [`terraform/stacks/phase`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/phase/) |
| `mgmt-vault-01` | 309 | pve-compute | Password manager | 192.168.0.31 | 1 | 0.5 GB | 6 GB | Active | [`terraform/stacks/vaultwarden`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/vaultwarden/) |
| `k3s-server-01` | 310 | pve-compute | k3s server | 192.168.0.40 | 6 | 8 GB | 64 GB | Active | [`terraform/stacks/k3s`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/k3s/) |
| `k3s-server-02` | 311 | pve-core | k3s server | 192.168.0.41 | 4 | 8 GB | 64 GB | Active | [`terraform/stacks/k3s`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/k3s/) |
| `k3s-server-03` | 312 | pve-lab | k3s server | 192.168.0.42 | 4 | 6 GB | 64 GB | Active | [`terraform/stacks/k3s`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/k3s/) |
| `storage-01` | 350 | pve-compute | Storage | 192.168.0.50 | 2 | 2 GB | 316 GB | Active | [`terraform/stacks/storage`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/storage/) |
| `infra-identity-01` | 354 | pve-lab | Single sign-on | 192.168.0.54 | 2 | 4 GB | 20 GB | Active | [`terraform/stacks/authentik`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/authentik/) |
| `infra-observability-01` | 355 | pve-management | Observability | 192.168.0.55 | 2 | 6 GB | 48 GB | Active (to verify) | [`terraform/stacks/observability`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/observability/) |
| `pg-01` | 361 | pve-core | PostgreSQL | 192.168.0.61 | 2 | 4 GB | 56 GB | Active | [`terraform/stacks/postgresql`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/postgresql/) |
| `pg-02` | 362 | pve-lab | PostgreSQL | 192.168.0.62 | 2 | 4 GB | 56 GB | Active | [`terraform/stacks/postgresql`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/postgresql/) |
| `pg-03` | 363 | pve-compute | PostgreSQL | 192.168.0.63 | 2 | 4 GB | 56 GB | Active | [`terraform/stacks/postgresql`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/postgresql/) |
| `dns-01` | 370 | pve-core | DNS | 192.168.0.70 | 1 | 1 GB | 16 GB | Active | [`terraform/stacks/dns`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/dns/) |
| `dns-02` | 371 | pve-lab | DNS | 192.168.0.71 | 1 | 1 GB | 16 GB | Active | [`terraform/stacks/dns`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/dns/) |
| `infra-edge-01` | 372 | pve-infra | Edge proxy | 192.168.0.72 | 2 | 0.5 GB | 4 GB | Active (to verify) | [`terraform/stacks/edge`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/edge/) |
| `infra-edge-02` | 373 | pve-core | Edge proxy | 192.168.0.73 | 2 | 0.5 GB | 4 GB | Active (to verify) | [`terraform/stacks/edge`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/edge/) |
| `jellyfin` | 381 | pve-infra | Media | 192.168.0.81 | 4 | 3 GB | 32 GB | Active | [`terraform/stacks/media`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/media/) |
| `seerr` | 382 | pve-infra | Media | 192.168.0.82 | 2 | 2 GB | 12 GB | Active | [`terraform/stacks/media`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/media/) |
| `radarr` | 383 | pve-infra | Media | 192.168.0.83 | 2 | 1 GB | 8 GB | Active | [`terraform/stacks/media`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/media/) |
| `sonarr` | 384 | pve-infra | Media | 192.168.0.84 | 2 | 1 GB | 8 GB | Active | [`terraform/stacks/media`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/media/) |
| `prowlarr` | 385 | pve-infra | Media | 192.168.0.85 | 1 | 0.75 GB | 6 GB | Active | [`terraform/stacks/media`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/media/) |
| `home-assistant-01` | 390 | pve-management | Home automation | 192.168.0.91 | 2 | 4 GB | 64 GB | Active | [`terraform/stacks/home-assistant`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/home-assistant/) |
| `lab-disp-01` | 901 | pve-lab | Disposable VM |  | 1 | 1 GB | 8 GB | Offline | Found on Proxmox node pve-lab (doku-lab); not defined in Git |
| `pbs` |  | truenas | Backup server | 192.168.0.15 | 2 | 4 GB |  | Offline | Proxmox Backup Server, a VM on TrueNAS. Stopped: its backup disk failed in November 2026 |
<!-- map:guests:end -->

Desktop and template machines are in NetBox and are not listed. Serial numbers and hardware addresses are in
NetBox only.

## Shared addresses

| Address | Held by | For |
|---|---|---|
| 192.168.0.45 | one of the three k3s servers at a time (kube-vip) | the Kubernetes API and the ingress: every `*.doku-lab.net` name of the platform |
| 192.168.0.60 | the PostgreSQL leader (Patroni, keepalived) | every database client |
| 192.168.0.20 | `dns-01` | the LAN's DNS |

More: [network and names](/docs/hubs/network-map). Where each guest is defined and how it is applied:
[deployment map](/docs/hubs/deployment-map).
