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
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2026-11-21T00:00:00.000Z'
---

# Infrastructure inventory

> **ID:** DOC-infrastructure-inventory · **Type:** reference · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [3b7dc74de0a4](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/3b7dc74de0a481ea73abc44abef07ed8f5b1c5ec/docs/reference/infrastructure-inventory.md) · `docs/reference/infrastructure-inventory.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/infrastructure-inventory.md)
>
> **Related:** [Platform architecture](/docs/architecture/platform) · [M013 — NetBox inventory and IPAM](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M013-netbox-inventory-and-ipam.md) · [TASK-030 — NetBox as the full inventory: real hardware, ports, cables, guests and diagram plugins](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-030-netbox-as-the-full-inventory-real-hardware-ports-cables-gues.md) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f)

This page is written by `make netbox-docs` from [NetBox](https://netbox.doku-lab.net) (LAN only), which is where
the inventory lives; NetBox also draws it (Topology Views for the network, Floorplan for the room). To change
something, change it where it is owned, then run the reconciliation and this target again:

- what a device is, its ports and addresses, what the old guests are: `services/netbox/inventory.yaml`;
- where a device sits, asset tags, comments: NetBox itself;
- the VMs of the platform: the OpenTofu roots under `terraform/stacks/`;
- state, size and hardware: read from the machines (`make netbox-discover`, `make netbox-discover-hardware`).

Serial numbers and hardware addresses are in NetBox only. "(to verify)" marks a record nobody has checked.

While a Proxmox node is down, Proxmox still lists its guests but cannot describe them (no name, state `unknown`,
no size). The reconciliation treats them as not observed: it plans and writes nothing about them (record, ports,
disks, addresses, tunnel ends), reports none of them as gone or as differing from Git, and NetBox keeps what it
holds. The same goes for a guest Proxmox reports in state `unknown` on a node that is up. `make netbox-plan` and the
15-minute autosync print one line per node instead, for example `review: doku-lab: Proxmox node pve-core is offline:
5 guest(s) not observed (306 ts-router-01, 311 k3s-server-02, …); NetBox keeps what it holds for them, …`. Everything
else is applied, and the run succeeds, so `AutomationJobStale` stays quiet; the node's own alerts report the outage.
Once the node is back and the next discovery describes its guests, they are compared again as before. A guest
missing from the list of a node that is up is still reported as gone (`Not on Proxmox`).

The reviewed plan is the plan applied (ADR-034). `make netbox-plan` saves the plan to `.local/netbox/plan.json`
(mode 0600; `NETBOX_PLAN` names another file) and prints its digest. `make netbox-apply NETBOX_APPLY_APPROVED=yes
NETBOX_PLAN_DIGEST=sha256:…` writes that file as it is, nothing computed again. It refuses, with nothing written:
- another digest or an edited file;
- a plan older than its snapshots allow (24 hours);
- a plan whose objects changed in NetBox since it was made;
- a plan that holds a conflict (`make netbox-plan` refuses it too, with nothing saved).

The 15-minute autosync plans and applies in one run (`netbox-sync.py sync`).

What a host reports about itself only fills what NetBox holds empty (doku-netbox's fill-only rule, ADR-034, since
doku-netbox 0.6.0): the device's serial number, each port's primary hardware address, and the processor, memory
modules and disks as inventory items (matched by serial number, then by name). A different value that NetBox holds
is a conflict, never an operation: another serial number, another primary address on the port, an address recorded
on another device, a part recorded with another serial or part number. NetBox keeps it until a person corrects NetBox
or the observation. The autosync writes everything else and prints each conflict, with values shown only as
fingerprints or shortened addresses. It also keeps the conflicts of its last run in `.local/netbox/sync-conflicts.txt`
(mode 0600, rewritten on every run, a first line with the time and the count).

A device marked `lifecycle: true` in `services/netbox/inventory.yaml` belongs to the host lifecycle (doku-netbox, ADR-034).
The reconciliation never writes the fields that lifecycle owns: its status, serial, asset tag, configuration context,
primary and out-of-band addresses, its ports' primary hardware address, its addresses' status and its parts. A
difference is a review line. It is created `planned`, its addresses `reserved`.

A machine given a new name keeps its device. The rename is declared on the entry (`renamed_from: <old name>`, for
example pve-rack, the former pve-infra), and the lifecycle's repurpose renames the device in place, keeping its history:
1. `make netbox-repurpose NETBOX_DEVICE=<name> NETBOX_OBSERVATION=<file>` takes the machine's hardware observation (the
   collector's `doku.hardware-observation/1`). It finds the device that holds the observed identity, never one by
   name, and it must be the entry's `renamed_from`, offline or in inventory. It saves the plan and prints its digest.
2. `make netbox-apply NETBOX_APPLY_APPROVED=yes NETBOX_PLAN=.local/netbox/repurpose-<name>.json NETBOX_PLAN_DIGEST=…`
   gives the device the new name and role and the state `planned`.

Until then the reconciliation plans nothing for the renamed entry and says why. `renamed_from` stays on the entry:
an entry of the old name, or a device of each name in NetBox, is refused, so the old device is never created again.

What a machine reports about itself goes into its device the same way: `make netbox-machine NETBOX_DEVICE=<name>
NETBOX_OBSERVATION=<file>` plans its serial number, system UUID, firmware version and date, hardware fingerprint and parts,
then `make netbox-apply` is given that plan and its digest. Only empty fields are filled; a different value already held,
or another model than the recorded one, is a conflict and nothing is saved. Without a device, the command declares these
device fields and moves each system UUID out of the configuration context into its field.

<!-- netbox:generated:start -->
## Devices

| Device | Role | Model | Address | Rack | Status | Description |
|---|---|---|---|---|---|---|
| access-point | Access point | TP-Link EAP720 | 192.168.0.2/24 |  | Active | Wi-Fi access point, managed on its own web interface |
| pfsense | Router | Lenovo ThinkCentre M75q Gen 2 | 192.168.0.1/24 |  | Active | AMD Ryzen 3, 8 GB RAM. pfSense, LAN gateway and DHCP; never changed or signed in to by automation |
| pve-compute | Hypervisor | Custom build Tower, ASUS mainboard, Ryzen 9 9950X3D | 192.168.0.14/24 |  | Active | AMD Ryzen 9 9950X3D, 32 threads, 30 GB usable RAM, 256 GB NVMe for Proxmox (since 2026-12-06) and 2 TB NVMe for the guests (storage lab-vms). The old environment until 2026-11-24 (then named pve-lab) |
| pve-core | Hypervisor | Lenovo ThinkStation P350 Tiny | 192.168.0.11/24 |  | Active | Intel Core i7-11700, 32 GB RAM, 256 GB NVMe for Proxmox and 1 TB NVMe for the guests (storage core-vms, since 2026-12-06), a 25 Gb SFP28 card |
| pve-infra | Hypervisor | Beelink Mini S | 192.168.0.12/24 |  | Offline | Intel Celeron N5095A, 16 GB RAM, 256 GB SATA SSD. Off since 2026-12-30, out of doku-lab, awaiting reinstallation |
| pve-lab | Hypervisor | ORIGIMAGIC Nebula Series | 192.168.0.16/24 |  | Active | AMD Ryzen 7 6800H, 28 GB usable RAM, 512 GB NVMe |
| pve-management | Hypervisor | Lenovo ThinkCentre M90q | 192.168.0.10/24 |  | Active | Intel Core i5-10500T, 32 GB RAM, 256 GB NVMe; hosts the admin workstation (ADR-002) |
| switch | Switch | QNAP QSW-M3216R-8S8T | 192.168.0.3/24 | rack-01 | Active | Core switch; every Proxmox host of doku-lab is plugged into it |
| truenas | NAS | Custom build NAS, ASRock N100M mainboard | 192.168.0.13/24 |  | Active | TrueNAS: Forgejo, Nextcloud, Plex, qBittorrent, Garage, the PBS VM. Pools: tank (2 x 8 TB mirror), fast-pool (1 TB NVMe), fastpool (1 TB USB SSD), backup-pool (1 TB USB), boot-pool (180 GB SATA SSD) |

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
| pve-compute | nvme0n1 | Disk | SAMSUNG MZVLB256HBHQ-000H1 | 256 GB nvme |
| pve-compute | nvme1n1 | Disk | Samsung SSD 990 PRO 2TB | 2000 GB nvme |
| pve-compute | Memory 1 | Memory | CP16G64C38U5B.M8D1 | 16 GB DDR5 5600 MT/s |
| pve-compute | Memory 2 | Memory | CP16G64C38U5B.M8D1 | 16 GB DDR5 5600 MT/s |
| pve-compute | CPU | Processor | AMD Ryzen 9 9950X3D 16-Core Processor | 16 cores, 32 threads |
| pve-core | nvme0n1 | Disk | Samsung SSD 970 EVO 1TB | 1000 GB nvme |
| pve-core | nvme1n1 | Disk | SAMSUNG MZVLB256HBHQ-000L7 | 256 GB nvme |
| pve-core | Memory 1 | Memory | 9905700-122.A00G | 16 GB DDR4 3200 MT/s |
| pve-core | Memory 2 | Memory | 9905700-095.A00G | 16 GB DDR4 3200 MT/s |
| pve-core | CPU | Processor | 11th Gen Intel(R) Core(TM) i7-11700 @ 2.50GHz | 8 cores, 16 threads |
| pve-infra | sda | Disk | NGFF 2280 256GB SSD | 256 GB sata |
| pve-infra | Memory 1 | Memory | HMA82GS6DJR8N-VK | 16 GB DDR4 2667 MT/s |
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
| 192.168.0.240/29 |  | Reserved | Disposable-VM workflow (TASK-058): slots lab-disp-01..04 at .241-.244 (VMIDs 901-904, pve-lab), above the DHCP pool; agents may write metrics and logs (ansible/vars/edge.yml) |

[//]: # (end of table)

| Address range | For | Description |
|---|---|---|
| 192.168.0.33 to 192.168.0.35 | CI runner | CI runners (VMIDs 303-305): .33 ci-runner-01, the trusted runner; .34-.35 the pool for public repositories (root ci-runner-pool, ADR-025, not applied yet) |
| 192.168.0.40 to 192.168.0.49 | k3s server | k3s nodes (VMIDs 310-349) |
| 192.168.0.50 to 192.168.0.53 | Storage | Storage VMs (VMIDs 350-353) |
| 192.168.0.54 to 192.168.0.59 |  | Infrastructure services outside k3s (ADR-020; VMIDs 354-359): .54 single sign-on, .55 observability |
| 192.168.0.60 to 192.168.0.69 | PostgreSQL | PostgreSQL: .60 virtual IP, .61-.69 members (VMIDs 360-369) |
| 192.168.0.70 to 192.168.0.71 | DNS | DNS VMs (VMIDs 370-371); their shared address is 192.168.0.20 |
| 192.168.0.72 to 192.168.0.79 | Edge proxy | Edge proxy containers (VMIDs 372-379); their shared address is 192.168.0.21 |
| 192.168.0.80 to 192.168.0.89 | Media | Media services, one container each (VMIDs 381-389); .80 was the first version's VM, deleted 2026-11-27 |
| 192.168.0.91 to 192.168.0.99 | Home automation | Home automation (VMIDs 390-399); .90 next to it is reserved for VM 700 |
| 192.168.0.100 to 192.168.0.200 |  | DHCP pool (pfSense), as stated in the k3s root; leases seen between .101 and .130 on 2026-11-20, the limits are not read from pfSense |

## Virtual machines and containers

### Cluster doku-lab

| Name | VMID | Host | Role | System | vCPU | Memory | Disk | Address | Status | Description |
|---|---|---|---|---|---|---|---|---|---|---|
| deploy-runner-01 | 302 | pve-compute | Deployment runner | Debian 13 | 6 | 4 GB | 24 GB | 192.168.0.32/24 | Active | terraform/stacks/deploy-runner |
| ci-runner-01 | 303 | pve-compute | CI runner | Debian 13 | 4 | 6 GB | 48 GB | 192.168.0.33/24 | Active | terraform/stacks/ci-runner |
| ts-router-01 | 306 | pve-core | Tailscale router | Debian 13 | 1 | 0.5 GB | 8 GB | 192.168.0.36/24 | Active | Tailscale subnet router for the LAN (ansible/playbooks/configure-tailscale-routers.yml); container moved from the old host on 2026-11-21, not defined by a root yet |
| ts-router-02 | 307 | pve-compute | Tailscale router | Debian 13 | 1 | 0.5 GB | 8 GB | 192.168.0.37/24 | Active | Tailscale subnet router for the LAN (ansible/playbooks/configure-tailscale-routers.yml); container moved from the old host on 2026-11-21, not defined by a root yet |
| mgmt-secrets-01 | 308 | pve-management | Secret store | Debian 13 | 2 | 4 GB | 20 GB | 192.168.0.38/24 | Active | terraform/stacks/phase |
| mgmt-vault-01 | 309 | pve-management | Password manager | Debian 13 | 1 | 0.5 GB | 6 GB | 192.168.0.31/24 | Active | terraform/stacks/vaultwarden |
| k3s-server-01 | 310 | pve-management | k3s server | Debian 13 | 6 | 8 GB | 64 GB | 192.168.0.40/24 | Active | terraform/stacks/k3s |
| k3s-server-02 | 311 | pve-core | k3s server | Debian 13 | 4 | 8 GB | 64 GB | 192.168.0.41/24 | Active | terraform/stacks/k3s |
| k3s-server-03 | 312 | pve-lab | k3s server | Debian 13 | 4 | 6 GB | 64 GB | 192.168.0.42/24 | Active | terraform/stacks/k3s |
| storage-01 | 350 | pve-compute | Storage | Debian 13 | 2 | 2 GB | 316 GB | 192.168.0.50/24 | Active | terraform/stacks/storage |
| infra-identity-01 | 354 | pve-lab | Single sign-on | Debian 13 | 2 | 4 GB | 20 GB | 192.168.0.54/24 | Active | terraform/stacks/authentik |
| infra-observability-01 | 355 | pve-management | Observability | Debian 13 | 2 | 6 GB | 48 GB | 192.168.0.55/24 | Active (to verify) | terraform/stacks/observability |
| pg-01 | 361 | pve-core | PostgreSQL | Debian 13 | 2 | 4 GB | 56 GB | 192.168.0.61/24 | Active | terraform/stacks/postgresql |
| pg-02 | 362 | pve-lab | PostgreSQL | Debian 13 | 2 | 4 GB | 56 GB | 192.168.0.62/24 | Active | terraform/stacks/postgresql |
| pg-03 | 363 | pve-compute | PostgreSQL | Debian 13 | 2 | 4 GB | 56 GB | 192.168.0.63/24 | Active | terraform/stacks/postgresql |
| dns-01 | 370 | pve-core | DNS | Debian 13 | 1 | 1 GB | 16 GB | 192.168.0.70/24 | Active | terraform/stacks/dns |
| dns-02 | 371 | pve-lab | DNS | Debian 13 | 1 | 1 GB | 16 GB | 192.168.0.71/24 | Active | terraform/stacks/dns |
| infra-edge-01 | 372 | pve-compute | Edge proxy | Debian 13 | 2 | 0.5 GB | 4 GB | 192.168.0.72/24 | Active (to verify) | terraform/stacks/edge |
| infra-edge-02 | 373 | pve-core | Edge proxy | Debian 13 | 2 | 0.5 GB | 4 GB | 192.168.0.73/24 | Active (to verify) | terraform/stacks/edge |
| jellyfin | 381 | pve-core | Media | Debian 13 | 4 | 3 GB | 32 GB | 192.168.0.81/24 | Offline | terraform/stacks/media |
| seerr | 382 | pve-core | Media | Debian 13 | 2 | 2 GB | 12 GB | 192.168.0.82/24 | Offline | terraform/stacks/media |
| radarr | 383 | pve-core | Media | Debian 13 | 2 | 1 GB | 8 GB | 192.168.0.83/24 | Offline | terraform/stacks/media |
| sonarr | 384 | pve-core | Media | Debian 13 | 2 | 1 GB | 8 GB | 192.168.0.84/24 | Offline | terraform/stacks/media |
| prowlarr | 385 | pve-core | Media | Debian 13 | 1 | 0.75 GB | 6 GB | 192.168.0.85/24 | Offline | terraform/stacks/media |
| home-assistant-01 | 390 | pve-core | Home automation | Home Assistant OS | 2 | 4 GB | 64 GB | 192.168.0.91/24 | Active | terraform/stacks/home-assistant |
| lab-disp-01 | 901 | pve-lab | Disposable VM | Linux | 1 | 1 GB | 8 GB |  | Offline | Found on Proxmox node pve-lab (doku-lab); not defined in Git |

5 desktop and template machines of this cluster are in NetBox and not listed here.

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
| 192.168.0.21/24 |  |  | VIP | Edge proxy pair's shared address, held by one container at a time (keepalived, ansible/roles/edge_proxy); the names whose backend is outside k3s answer it |
| 192.168.0.31/24 | mgmt-vault-01 net0 |  |  | mgmt-vault-01 |
| 192.168.0.32/24 | deploy-runner-01 net0 |  |  | deploy-runner-01 |
| 192.168.0.33/24 | ci-runner-01 net0 |  |  | ci-runner-01 |
| 192.168.0.36/24 | ts-router-01 net0 |  |  | ts-router-01 |
| 192.168.0.37/24 | ts-router-02 net0 |  |  | ts-router-02 |
| 192.168.0.38/24 | mgmt-secrets-01 net0 |  |  | mgmt-secrets-01 |
| 192.168.0.40/24 | k3s-server-01 net0 |  |  | k3s-server-01 |
| 192.168.0.41/24 | k3s-server-02 net0 |  |  | k3s-server-02 |
| 192.168.0.42/24 | k3s-server-03 net0 |  |  | k3s-server-03 |
| 192.168.0.45/24 |  |  | VIP | k3s shared address: API and ingress, held by one server at a time (kube-vip, ansible/roles/k3s); the published names answer it |
| 192.168.0.50/24 | storage-01 net0 |  |  | storage-01 |
| 192.168.0.54/24 | infra-identity-01 net0 |  |  | infra-identity-01 |
| 192.168.0.55/24 | infra-observability-01 net0 |  |  | infra-observability-01 |
| 192.168.0.60/24 |  |  | VIP | PostgreSQL primary (Patroni virtual IP, terraform/stacks/postgresql) |
| 192.168.0.61/24 | pg-01 net0 |  |  | pg-01 |
| 192.168.0.62/24 | pg-02 net0 |  |  | pg-02 |
| 192.168.0.63/24 | pg-03 net0 |  |  | pg-03 |
| 192.168.0.70/24 | dns-01 net0 |  |  | dns-01 |
| 192.168.0.71/24 | dns-02 net0 |  |  | dns-02 |
| 192.168.0.72/24 | infra-edge-01 net0 |  |  | infra-edge-01 |
| 192.168.0.73/24 | infra-edge-02 net0 |  |  | infra-edge-02 |
| 192.168.0.81/24 | jellyfin net0 |  |  | jellyfin |
| 192.168.0.82/24 | seerr net0 |  |  | seerr |
| 192.168.0.83/24 | radarr net0 |  |  | radarr |
| 192.168.0.84/24 | sonarr net0 |  |  | sonarr |
| 192.168.0.85/24 | prowlarr net0 |  |  | prowlarr |
| 192.168.0.90/24 |  |  | Reserved | Reserved for the Windows service VM 700 (moved from the old host, kept off); the edge route dropper.doku-lab.net forwards to it |
| 192.168.0.91/24 | home-assistant-01 net0 |  |  | home-assistant-01 |
| 192.168.0.241/24 |  |  | Reserved | lab-disp-01 (VMID 901, pve-lab), disposable-VM workflow, TASK-058 |
| 192.168.0.242/24 |  |  | Reserved | lab-disp-02 (VMID 902, pve-lab), disposable-VM workflow, TASK-058 |
| 192.168.0.243/24 |  |  | Reserved | lab-disp-03 (VMID 903, pve-lab), disposable-VM workflow, TASK-058 |
| 192.168.0.244/24 |  |  | Reserved | lab-disp-04 (VMID 904, pve-lab), disposable-VM workflow, TASK-058 |

## Services

| Machine | Service | Protocol | Ports | Description |
|---|---|---|---|---|
| access-point | Web interface | TCP | 443 |  |
| dns-01 | AdGuard Home web interface | TCP | 80 |  |
| dns-01 | DNS | UDP | 53 |  |
| dns-02 | AdGuard Home web interface | TCP | 80 |  |
| dns-02 | DNS | UDP | 53 |  |
| home-assistant-01 | Home Assistant | TCP | 80, 8123 | homeassistant.doku-lab.net through Traefik on k3s, LAN only; http://homeassistant.home.arpa goes straight to the VM; port 8123 redirects to port 80 (Home Assistant 2026.11) |
| infra-edge-01 | Health and metrics | TCP | 8082 | LAN only |
| infra-edge-01 | Reverse proxy (Traefik) | TCP | 80, 443 | The names whose backend is outside k3s (ansible/vars/edge.yml); clients use the shared address 192.168.0.21 |
| infra-edge-02 | Health and metrics | TCP | 8082 | LAN only |
| infra-edge-02 | Reverse proxy (Traefik) | TCP | 80, 443 | The names whose backend is outside k3s (ansible/vars/edge.yml); clients use the shared address 192.168.0.21 |
| infra-identity-01 | Authentik | TCP | 9000 | auth.doku-lab.net through the edge proxy pair, LAN only; reachable from the edge containers, the k3s servers (forward authentication) and the workstation |
| infra-observability-01 | Grafana | TCP | 3000 | grafana.doku-lab.net through the edge proxy pair, LAN only |
| infra-observability-01 | Loki | TCP | 3100 | Written through logs.doku-lab.net (edge, managed hosts, write path only) and by the cluster's collector |
| infra-observability-01 | VictoriaMetrics | TCP | 8428 | Written through metrics.doku-lab.net (edge, managed hosts, write path only) and by the cluster's collector; read by Grafana, vmalert and the Homepage |
| infra-observability-01 | vmalert and Alertmanager | TCP | 8880, 9093 | Alert rules from Git, notifications to Discord |
| jellyfin | BitTorrent | TCP | 6881 |  |
| jellyfin | Jellyfin | TCP | 8096 | jellyfin.doku-lab.net through the edge proxy pair |
| jellyfin | Media tools | TCP | 7878, 8989, 9696 | Radarr, Sonarr, Prowlarr: media.doku-lab.net behind Authentik; Traefik, the other media containers and the workstation only |
| jellyfin | Seerr | TCP | 5055 | seerr.doku-lab.net through the edge proxy pair |
| k3s-server-01 | Ingress (Traefik) | TCP | 80, 443 |  |
| k3s-server-01 | Kubernetes API | TCP | 6443 |  |
| k3s-server-02 | Ingress (Traefik) | TCP | 80, 443 |  |
| k3s-server-02 | Kubernetes API | TCP | 6443 |  |
| k3s-server-03 | Ingress (Traefik) | TCP | 80, 443 |  |
| k3s-server-03 | Kubernetes API | TCP | 6443 |  |
| mgmt-secrets-01 | Phase Console | TCP | 3000, 8000 | phase.doku-lab.net through the edge proxy pair, LAN only; frontend and API, reachable from the edge containers and the workstation |
| mgmt-vault-01 | Vaultwarden | TCP | 8080 | vault.doku-lab.net through the edge proxy pair, LAN only |
| pfsense | Web interface | TCP | 443 | pfsense.doku-lab.net, through the edge proxy pair, from the LAN only |
| pg-01 | PostgreSQL | TCP | 5432 | Clients use the virtual IP 192.168.0.60 |
| pg-02 | PostgreSQL | TCP | 5432 | Clients use the virtual IP 192.168.0.60 |
| pg-03 | PostgreSQL | TCP | 5432 | Clients use the virtual IP 192.168.0.60 |
| prowlarr | BitTorrent | TCP | 6881 |  |
| prowlarr | Jellyfin | TCP | 8096 | jellyfin.doku-lab.net through the edge proxy pair |
| prowlarr | Media tools | TCP | 7878, 8989, 9696 | Radarr, Sonarr, Prowlarr: media.doku-lab.net behind Authentik; Traefik, the other media containers and the workstation only |
| prowlarr | Seerr | TCP | 5055 | seerr.doku-lab.net through the edge proxy pair |
| radarr | BitTorrent | TCP | 6881 |  |
| radarr | Jellyfin | TCP | 8096 | jellyfin.doku-lab.net through the edge proxy pair |
| radarr | Media tools | TCP | 7878, 8989, 9696 | Radarr, Sonarr, Prowlarr: media.doku-lab.net behind Authentik; Traefik, the other media containers and the workstation only |
| radarr | Seerr | TCP | 5055 | seerr.doku-lab.net through the edge proxy pair |
| seerr | BitTorrent | TCP | 6881 |  |
| seerr | Jellyfin | TCP | 8096 | jellyfin.doku-lab.net through the edge proxy pair |
| seerr | Media tools | TCP | 7878, 8989, 9696 | Radarr, Sonarr, Prowlarr: media.doku-lab.net behind Authentik; Traefik, the other media containers and the workstation only |
| seerr | Seerr | TCP | 5055 | seerr.doku-lab.net through the edge proxy pair |
| sonarr | BitTorrent | TCP | 6881 |  |
| sonarr | Jellyfin | TCP | 8096 | jellyfin.doku-lab.net through the edge proxy pair |
| sonarr | Media tools | TCP | 7878, 8989, 9696 | Radarr, Sonarr, Prowlarr: media.doku-lab.net behind Authentik; Traefik, the other media containers and the workstation only |
| sonarr | Seerr | TCP | 5055 | seerr.doku-lab.net through the edge proxy pair |
| storage-01 | NFS | TCP | 2049 |  |
| switch | Web interface | TCP | 80, 443 | switch.doku-lab.net, through the edge proxy pair, from the LAN only |
| truenas | Forgejo | TCP | 30142, 30143 | git.doku-lab.net, through the edge proxy pair (ansible/vars/edge.yml) |
| truenas | Garage S3 API | TCP | 30188 | s3.doku-lab.net, through the edge proxy pair, LAN only; the central S3 service (TASK-068) |
| truenas | Garage admin API | TCP | 30190 | Health, metrics and administration of Garage, LAN only, not routed; token in the store path /garage |
| truenas | Nextcloud | TCP | 30027 | cloud.doku-lab.net, through the edge proxy pair (ansible/vars/edge.yml) |
| truenas | TrueNAS web interface | TCP | 81, 444 |  |
<!-- netbox:generated:end -->
