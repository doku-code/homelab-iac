---
title: Infrastructure inventory
description: 'Devices, cabling, networks, addresses and virtual machines of the homelab, generated from NetBox: change NetBox or services/netbox/inventory.yaml, not this page.'
published: true
tags:
- reference
- current
- netbox
- inventory
- hardware
- network
editor: markdown
date: '2026-11-30T00:00:00.000Z'
dateCreated: '2026-11-21T00:00:00.000Z'
---

# Infrastructure inventory

> **ID:** DOC-infrastructure-inventory · **Type:** reference · **Status:** current · **Updated:** 2026-11-30 · **Source:** Homelab/homelab-iac · commit [2a40df0d0870](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2a40df0d0870074cd28ad82e0efc24d19a2b8327/docs/reference/infrastructure-inventory.md) · `docs/reference/infrastructure-inventory.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/infrastructure-inventory.md)
>
> **Related:** [Target homelab platform architecture](/docs/architecture/platform) · [M013 — NetBox inventory and IPAM](/milestones/m013-netbox-inventory-and-ipam) · [TASK-030 — NetBox as the full inventory: real hardware, ports, cables, guests and diagram plugins](/tasks/task-030-netbox-as-the-full-inventory-real-hardware-ports-cables-gues) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f)

This page is written by `make netbox-docs` from [NetBox](https://netbox.doku-lab.net) (LAN only), which is where
the inventory lives; NetBox also draws it (Topology Views for the network, Floorplan for the room). To change
something, change it where it is owned, then run the reconciliation and this target again:

- what a device is, its ports and addresses, what the old guests are: `services/netbox/inventory.yaml`;
- where a device sits, asset tags, comments: NetBox itself;
- the VMs of the platform: the OpenTofu roots under `terraform/stacks/`;
- state, size and hardware: read from the machines (`make netbox-discover`, `make netbox-discover-hardware`).

Serial numbers and hardware addresses are in NetBox only. "(to verify)" marks a record nobody has checked.

<!-- netbox:generated:start -->
## Devices

| Device | Role | Model | Address | Rack | Status | Description |
|---|---|---|---|---|---|---|
| access-point | Access point | TP-Link EAP720 | 192.168.0.2/24 |  | Active | Wi-Fi access point, managed on its own web interface |
| pfsense | Router | Lenovo ThinkCentre M75q Gen 2 | 192.168.0.1/24 |  | Active | AMD Ryzen 3, 8 GB RAM. pfSense, LAN gateway and DHCP; never changed or signed in to by automation |
| pve-compute | Hypervisor | Custom build Tower, ASUS mainboard, Ryzen 9 9950X3D | 192.168.0.14/24 |  | Active | AMD Ryzen 9 9950X3D, 32 threads, 30 GB usable RAM, 1 TB and 2 TB NVMe. The old environment until 2026-11-24 (then named pve-lab) |
| pve-core | Hypervisor | Lenovo ThinkStation P350 Tiny | 192.168.0.11/24 |  | Active | Intel Core i7-11700, 32 GB RAM, 1 TB NVMe, a 25 Gb SFP28 card |
| pve-infra | Hypervisor | Beelink Mini S | 192.168.0.12/24 |  | Active | Intel Celeron N5095A, 8 GB RAM, 256 GB SATA SSD |
| pve-lab | Hypervisor | ORIGIMAGIC Nebula Series | 192.168.0.16/24 |  | Active | AMD Ryzen 7 6800H, 28 GB usable RAM, 512 GB NVMe |
| pve-management | Hypervisor | Lenovo ThinkCentre M90q | 192.168.0.10/24 |  | Active | Intel Core i5-10500T, 32 GB RAM, 256 GB NVMe; hosts the admin workstation (ADR-002) |
| switch | Switch | QNAP QSW-M3216R-8S8T | 192.168.0.3/24 | rack-01 | Active | Core switch; every Proxmox host of doku-lab is plugged into it |
| truenas | NAS | Custom build NAS, ASRock N100M mainboard | 192.168.0.13/24 |  | Active | TrueNAS: Forgejo, Nextcloud, Plex, qBittorrent, Garage, the PBS VM; pools tank (2 x 8 TB mirror), fast-pool (1 TB NVMe, pve-core's former boot disk, one disk: the apps since 2026-12-06), fastpool (1 TB USB SSD: downloads), backup-pool (1 TB USB disk: PBS datastore, installation media), boot-pool (180 GB SATA SSD alone since 2026-12-07, no mirror; the eUSB module stays installed, unused). Not built from this repository |

## Cabling

| From | To | Cable | Known from |
|---|---|---|---|
| access-point eth0 | switch 3 |  | entered |
| pfsense lan | switch 1 |  | entered |
| pve-compute enp1s0f1np1 | switch 16 |  | announced by the switch (LLDP) |
| pve-core enp1s0np0 | switch 15 |  | announced by the switch (LLDP) |
| pve-core nic0 | switch 8 |  | announced by the switch (LLDP) |
| pve-infra nic0 | switch 6 |  | announced by the switch (LLDP) |
| pve-lab nic0 | switch 7 |  | announced by the switch (LLDP) |
| pve-management nic0 | switch 5 |  | announced by the switch (LLDP) |
| truenas enp1s0 | switch 14 | dac-passive | entered |

## Hardware of the hosts

| Device | Part | Kind | Model | Details |
|---|---|---|---|---|
| pve-compute | nvme0n1 | Disk | Samsung SSD 970 EVO 1TB | 1000 GB nvme |
| pve-compute | nvme1n1 | Disk | Samsung SSD 990 PRO 2TB | 2000 GB nvme |
| pve-compute | Memory 1 | Memory | CP16G64C38U5B.M8D1 | 16 GB DDR5 5600 MT/s |
| pve-compute | Memory 2 | Memory | CP16G64C38U5B.M8D1 | 16 GB DDR5 5600 MT/s |
| pve-compute | CPU | Processor | AMD Ryzen 9 9950X3D 16-Core Processor | 16 cores, 32 threads |
| pve-core | nvme0n1 | Disk | KINGSTON SNVS1000G | 1000 GB nvme |
| pve-core | Memory 1 | Memory | 9905700-122.A00G | 16 GB DDR4 3200 MT/s |
| pve-core | Memory 2 | Memory | 9905700-095.A00G | 16 GB DDR4 3200 MT/s |
| pve-core | CPU | Processor | 11th Gen Intel(R) Core(TM) i7-11700 @ 2.50GHz | 8 cores, 16 threads |
| pve-infra | sda | Disk | NGFF 2280 256GB SSD | 256 GB sata |
| pve-infra | Memory 1 | Memory | DDR4 NB 8G 2666 | 8 GB DDR4 2667 MT/s |
| pve-infra | CPU | Processor | Intel(R) Celeron(R) N5095A @ 2.00GHz | 4 cores, 4 threads |
| pve-lab | nvme0n1 | Disk | HighRel 512GB SSD | 512 GB nvme |
| pve-lab | Memory 1 | Memory |  | 16 GB DDR5 4800 MT/s |
| pve-lab | Memory 2 | Memory |  | 16 GB DDR5 4800 MT/s |
| pve-lab | CPU | Processor | AMD Ryzen 7 6800H with Radeon Graphics | 8 cores, 16 threads |
| pve-management | nvme0n1 | Disk | KBG6AZNV256G LA KIOXIA | 256 GB nvme |
| pve-management | Memory 1 | Memory | ERD4CA8A2Z1ABCZ01 | 16 GB DDR4 3200 MT/s |
| pve-management | Memory 2 | Memory | ERD4CA8A2Z1ABCZ01 | 16 GB DDR4 3200 MT/s |
| pve-management | CPU | Processor | Intel(R) Core(TM) i5-10500T CPU @ 2.30GHz | 6 cores, 12 threads |

## Networks

| Prefix | Role | Status | Description |
|---|---|---|---|
| 10.42.0.0/16 | Kubernetes | Active | k3s pod network (ansible/roles/k3s/defaults); exists only inside the cluster |
| 10.43.0.0/16 | Kubernetes | Active | k3s service network (ansible/roles/k3s/defaults); exists only inside the cluster |
| 100.64.0.0/10 | Overlay network | Container | Tailscale addresses (tailnet); ts-router-01 and ts-router-02 route the LAN to it |
| 192.168.0.0/24 |  | Active | LAN, gateway 192.168.0.1 (pfSense) |

| Address range | For | Description |
|---|---|---|
| 192.168.0.40 to 192.168.0.49 | k3s server | k3s nodes (VMIDs 310-349) |
| 192.168.0.50 to 192.168.0.59 | Storage | Storage VMs (VMIDs 350-359) |
| 192.168.0.60 to 192.168.0.69 | PostgreSQL | PostgreSQL: .60 virtual IP, .61-.69 members (VMIDs 360-369) |
| 192.168.0.70 to 192.168.0.79 | DNS | DNS VMs (VMIDs 370-379) |
| 192.168.0.80 to 192.168.0.89 | Media | Media services, one container each (VMIDs 381-389); .80 was the first version's VM, deleted 2026-11-27 |
| 192.168.0.91 to 192.168.0.99 | Home automation | Home automation (VMIDs 390-399); .90 next to it is reserved for VM 700 |
| 192.168.0.100 to 192.168.0.200 |  | DHCP pool (pfSense), as stated in the k3s root; leases seen between .101 and .130 on 2026-11-20, the limits are not read from pfSense |

## Virtual machines and containers

### Cluster doku-lab

| Name | VMID | Host | Role | System | vCPU | Memory | Disk | Address | Status | Description |
|---|---|---|---|---|---|---|---|---|---|---|
| mgmt-control-01 | 100 | pve-management | Admin workstation | Ubuntu 26.04 | 12 | 10 GB | 120 GB | 192.168.0.39/24 | Active | terraform/stacks/pve-management-control |
| deploy-runner-01 | 302 | pve-compute | Deployment runner | Debian 13 | 6 | 4 GB | 24 GB | 192.168.0.32/24 | Active | terraform/stacks/deploy-runner |
| ci-runner-01 | 303 | pve-compute | CI runner | Debian 13 | 4 | 6 GB | 48 GB | 192.168.0.33/24 | Active | terraform/stacks/ci-runner |
| ts-router-01 | 306 | pve-core | Tailscale router | Debian 13 | 1 | 0.5 GB | 8 GB | 192.168.0.36/24 | Active | Tailscale subnet router for the LAN (ansible/playbooks/configure-tailscale-routers.yml); container moved from the old host on 2026-11-21, not defined by a root yet |
| ts-router-02 | 307 | pve-management | Tailscale router | Debian 13 | 1 | 0.5 GB | 8 GB | 192.168.0.37/24 | Active | Tailscale subnet router for the LAN (ansible/playbooks/configure-tailscale-routers.yml); container moved from the old host on 2026-11-21, not defined by a root yet |
| k3s-server-01 | 310 | pve-compute | k3s server | Debian 13 | 6 | 12 GB | 64 GB | 192.168.0.40/24 | Active | terraform/stacks/k3s |
| k3s-server-02 | 311 | pve-core | k3s server | Debian 13 | 4 | 8 GB | 64 GB | 192.168.0.41/24 | Active | terraform/stacks/k3s |
| k3s-server-03 | 312 | pve-lab | k3s server | Debian 13 | 4 | 6 GB | 64 GB | 192.168.0.42/24 | Active | terraform/stacks/k3s |
| storage-01 | 350 | pve-compute | Storage | Debian 13 | 2 | 2 GB | 316 GB | 192.168.0.50/24 | Active | terraform/stacks/storage |
| pg-01 | 361 | pve-core | PostgreSQL | Debian 13 | 2 | 4 GB | 56 GB | 192.168.0.61/24 | Active | terraform/stacks/postgresql |
| pg-02 | 362 | pve-lab | PostgreSQL | Debian 13 | 2 | 4 GB | 56 GB | 192.168.0.62/24 | Active | terraform/stacks/postgresql |
| pg-03 | 363 | pve-compute | PostgreSQL | Debian 13 | 2 | 2 GB | 56 GB | 192.168.0.63/24 | Active | terraform/stacks/postgresql |
| dns-01 | 370 | pve-core | DNS | Debian 13 | 1 | 1 GB | 16 GB | 192.168.0.70/24 | Active | terraform/stacks/dns |
| dns-02 | 371 | pve-lab | DNS | Debian 13 | 1 | 1 GB | 16 GB | 192.168.0.71/24 | Active | terraform/stacks/dns |
| jellyfin | 381 | pve-infra | Media | Debian 13 | 4 | 3 GB | 32 GB | 192.168.0.81/24 | Active | terraform/stacks/media |
| seerr | 382 | pve-infra | Media | Debian 13 | 2 | 2 GB | 12 GB | 192.168.0.82/24 | Active | terraform/stacks/media |
| radarr | 383 | pve-infra | Media | Debian 13 | 2 | 1 GB | 8 GB | 192.168.0.83/24 | Active | terraform/stacks/media |
| sonarr | 384 | pve-infra | Media | Debian 13 | 2 | 1 GB | 8 GB | 192.168.0.84/24 | Active | terraform/stacks/media |
| prowlarr | 385 | pve-infra | Media | Debian 13 | 1 | 0.75 GB | 6 GB | 192.168.0.85/24 | Active | terraform/stacks/media |
| home-assistant-01 | 390 | pve-management | Home automation | Home Assistant OS | 2 | 4 GB | 64 GB | 192.168.0.91/24 | Active | terraform/stacks/home-assistant |

4 desktop and template machines of this cluster are in NetBox and not listed here.

### Cluster truenas

| Name | VMID | Host | Role | System | vCPU | Memory | Disk | Address | Status | Description |
|---|---|---|---|---|---|---|---|---|---|---|
| pbs |  | truenas | Backup server | Proxmox Backup Server | 2 | 4 GB |  | 192.168.0.15/24 | Offline | Proxmox Backup Server, a VM on TrueNAS. Stopped: its backup disk failed in November 2026 |

## Tunnels

| Tunnel | Kind | Group | Members | Description |
|---|---|---|---|---|
| tailscale-lan | WireGuard | Tailscale | ts-router-01 tailscale0, ts-router-02 tailscale0 | Tailnet access to 192.168.0.0/24 through two subnet routers; one serves the route, the other takes over when it stops |

## Wi-Fi radios

| Device | Radio | Standard | Role | Networks carried | Description |
|---|---|---|---|---|---|
| access-point | wlan0 | IEEE 802.11be (Wi-Fi 7) | Access point | 0 | 2.4 GHz radio |
| access-point | wlan1 | IEEE 802.11be (Wi-Fi 7) | Access point | 0 | 5 GHz radio |

The names of the Wi-Fi networks and the addresses inside the tailnet are in NetBox only.

## Addresses

| Address | On | Name | Kind | Description |
|---|---|---|---|---|
| 192.168.0.1/24 | pfsense lan |  |  | pfsense |
| 192.168.0.2/24 | access-point eth0 |  |  | access-point |
| 192.168.0.3/24 | switch vlan1 |  |  | switch |
| 192.168.0.9/24 | pve-core amt |  |  | pve-core |
| 192.168.0.10/24 | pve-management vmbr0 |  |  | pve-management |
| 192.168.0.11/24 | pve-core vmbr0 |  |  | pve-core |
| 192.168.0.12/24 | pve-infra vmbr0 |  |  | pve-infra |
| 192.168.0.13/24 | truenas bond0 |  |  | truenas |
| 192.168.0.14/24 | pve-compute vmbr0 |  |  | pve-compute |
| 192.168.0.15/24 | pbs net0 |  | Reserved | pbs |
| 192.168.0.16/24 | pve-lab vmbr0 |  |  | pve-lab |
| 192.168.0.20/24 | dns-01 net0 | adguard.doku-lab.net | Secondary | LAN DNS service address, shared by dns-01 and dns-02 through keepalived; recorded on the primary (ansible/vars/dns.yml) |
| 192.168.0.32/24 | deploy-runner-01 net0 |  |  | deploy-runner-01 |
| 192.168.0.33/24 | ci-runner-01 net0 |  |  | ci-runner-01 |
| 192.168.0.36/24 | ts-router-01 net0 |  |  | ts-router-01 |
| 192.168.0.37/24 | ts-router-02 net0 |  |  | ts-router-02 |
| 192.168.0.39/24 | mgmt-control-01 net0 |  |  | mgmt-control-01 |
| 192.168.0.40/24 | k3s-server-01 net0 |  |  | k3s-server-01 |
| 192.168.0.41/24 | k3s-server-02 net0 |  |  | k3s-server-02 |
| 192.168.0.42/24 | k3s-server-03 net0 |  |  | k3s-server-03 |
| 192.168.0.45/24 |  |  | VIP | k3s shared address: API and ingress, held by one server at a time (kube-vip, ansible/roles/k3s); the published names answer it |
| 192.168.0.50/24 | storage-01 net0 |  |  | storage-01 |
| 192.168.0.60/24 |  |  | VIP | PostgreSQL primary (Patroni virtual IP, terraform/stacks/postgresql) |
| 192.168.0.61/24 | pg-01 net0 |  |  | pg-01 |
| 192.168.0.62/24 | pg-02 net0 |  |  | pg-02 |
| 192.168.0.63/24 | pg-03 net0 |  |  | pg-03 |
| 192.168.0.70/24 | dns-01 net0 |  |  | dns-01 |
| 192.168.0.71/24 | dns-02 net0 |  |  | dns-02 |
| 192.168.0.81/24 | jellyfin net0 |  |  | jellyfin |
| 192.168.0.82/24 | seerr net0 |  |  | seerr |
| 192.168.0.83/24 | radarr net0 |  |  | radarr |
| 192.168.0.84/24 | sonarr net0 |  |  | sonarr |
| 192.168.0.85/24 | prowlarr net0 |  |  | prowlarr |
| 192.168.0.90/24 |  |  | Reserved | Reserved for the Windows service VM 700 (moved from the old host, kept off); the Traefik route dropper.doku-lab.net forwards to it |
| 192.168.0.91/24 | home-assistant-01 net0 |  |  | home-assistant-01 |

## Services

| Machine | Service | Protocol | Ports | Description |
|---|---|---|---|---|
| access-point | Web interface | TCP | 443 |  |
| dns-01 | AdGuard Home web interface | TCP | 80 |  |
| dns-01 | DNS | UDP | 53 |  |
| dns-02 | AdGuard Home web interface | TCP | 80 |  |
| dns-02 | DNS | UDP | 53 |  |
| home-assistant-01 | Home Assistant | TCP | 8123 | http://homeassistant.home.arpa:8123, direct: no ingress in between |
| jellyfin | BitTorrent | TCP | 6881 |  |
| jellyfin | Jellyfin | TCP | 8096 | jellyfin.doku-lab.net through Traefik on k3s |
| jellyfin | Media tools | TCP | 7878, 8989, 9696 | Radarr, Sonarr, Prowlarr: media.doku-lab.net behind Authentik; Traefik, the other media containers and the workstation only |
| jellyfin | Seerr | TCP | 5055 | seerr.doku-lab.net through Traefik on k3s |
| k3s-server-01 | Ingress (Traefik) | TCP | 80, 443 |  |
| k3s-server-01 | Kubernetes API | TCP | 6443 |  |
| k3s-server-02 | Ingress (Traefik) | TCP | 80, 443 |  |
| k3s-server-02 | Kubernetes API | TCP | 6443 |  |
| k3s-server-03 | Ingress (Traefik) | TCP | 80, 443 |  |
| k3s-server-03 | Kubernetes API | TCP | 6443 |  |
| pfsense | Web interface | TCP | 443 | pfsense.doku-lab.net, through Traefik on k3s, from the LAN only |
| pg-01 | PostgreSQL | TCP | 5432 | Clients use the virtual IP 192.168.0.60 |
| pg-02 | PostgreSQL | TCP | 5432 | Clients use the virtual IP 192.168.0.60 |
| pg-03 | PostgreSQL | TCP | 5432 | Clients use the virtual IP 192.168.0.60 |
| prowlarr | BitTorrent | TCP | 6881 |  |
| prowlarr | Jellyfin | TCP | 8096 | jellyfin.doku-lab.net through Traefik on k3s |
| prowlarr | Media tools | TCP | 7878, 8989, 9696 | Radarr, Sonarr, Prowlarr: media.doku-lab.net behind Authentik; Traefik, the other media containers and the workstation only |
| prowlarr | Seerr | TCP | 5055 | seerr.doku-lab.net through Traefik on k3s |
| radarr | BitTorrent | TCP | 6881 |  |
| radarr | Jellyfin | TCP | 8096 | jellyfin.doku-lab.net through Traefik on k3s |
| radarr | Media tools | TCP | 7878, 8989, 9696 | Radarr, Sonarr, Prowlarr: media.doku-lab.net behind Authentik; Traefik, the other media containers and the workstation only |
| radarr | Seerr | TCP | 5055 | seerr.doku-lab.net through Traefik on k3s |
| seerr | BitTorrent | TCP | 6881 |  |
| seerr | Jellyfin | TCP | 8096 | jellyfin.doku-lab.net through Traefik on k3s |
| seerr | Media tools | TCP | 7878, 8989, 9696 | Radarr, Sonarr, Prowlarr: media.doku-lab.net behind Authentik; Traefik, the other media containers and the workstation only |
| seerr | Seerr | TCP | 5055 | seerr.doku-lab.net through Traefik on k3s |
| sonarr | BitTorrent | TCP | 6881 |  |
| sonarr | Jellyfin | TCP | 8096 | jellyfin.doku-lab.net through Traefik on k3s |
| sonarr | Media tools | TCP | 7878, 8989, 9696 | Radarr, Sonarr, Prowlarr: media.doku-lab.net behind Authentik; Traefik, the other media containers and the workstation only |
| sonarr | Seerr | TCP | 5055 | seerr.doku-lab.net through Traefik on k3s |
| storage-01 | NFS | TCP | 2049 |  |
| switch | Web interface | TCP | 80, 443 | switch.doku-lab.net, through Traefik on k3s, from the LAN only |
| truenas | Forgejo | TCP | 30142, 30143 | git.doku-lab.net, through the edge proxy pair (ansible/vars/edge.yml) |
| truenas | Nextcloud | TCP | 30027 | cloud.doku-lab.net, through the edge proxy pair (ansible/vars/edge.yml) |
| truenas | TrueNAS web interface | TCP | 81, 444 |  |
<!-- netbox:generated:end -->
