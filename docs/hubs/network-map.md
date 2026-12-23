---
title: Network and names
description: 'Which name answers where: the LAN''s DNS answers, the shared addresses and the route behind each name.'
published: true
tags:
- guide
- current
- map
- network
- dns
- ingress
editor: markdown
date: '2026-11-25T00:00:00.000Z'
dateCreated: '2026-11-25T00:00:00.000Z'
---

# Network and names

> **ID:** GUIDE-map-network · **Type:** guide · **Status:** current · **Updated:** 2026-11-25 · **Source:** Homelab/homelab-iac · commit [77ecddc27c5f](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/77ecddc27c5f22078a8ff6072da888c79e215352/docs/hubs/network-map.md) · `docs/hubs/network-map.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/hubs/network-map.md)
>
> **Related:** [Infrastructure inventory](/docs/reference/infrastructure-inventory) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f)

One LAN, 192.168.0.0/24, behind pfSense (never changed by automation). `dns-01` answers the names below for the LAN;
almost all of them point at the cluster's shared address, where Traefik picks the route and presents the
certificate that cert-manager keeps valid.

::block-diagram
```mermaid
flowchart LR
  client["A machine on the LAN"] -->|asks a name| dns["dns-01 · 192.168.0.20<br/>AdGuard Home"]
  client -->|HTTPS| vip["192.168.0.45<br/>shared address, kube-vip"]
  vip --> traefik["Traefik on k3s"]
  traefik --> svc["Services on k3s"]
  traefik --> outside["TrueNAS, Proxmox hosts,<br/>switch, pfSense"]
  internet["Internet"] -->|Cloudflare tunnel| traefik
```
::

## Names answered on the LAN

From [`ansible/vars/dns.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/vars/dns.yml) (`make dns-configure` writes it to AdGuard Home); the route
is the file that names the host for Traefik.

<!-- map:names:start -->
| Name | LAN answer | Answered by | Route |
|---|---|---|---|
| `adguard.doku-lab.net` | 192.168.0.20 | dns-01 or dns-02 (AdGuard Home, shared address) |  |
| `argocd.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/argocd/access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/access.yaml) |
| `auth.doku-lab.net` | 192.168.0.21 |  |  |
| `cloud.doku-lab.net` | 192.168.0.21 |  |  |
| `dropper.doku-lab.net` | 192.168.0.21 |  |  |
| `garage.doku-lab.net` | 192.168.0.21 |  |  |
| `git.doku-lab.net` | 192.168.0.21 |  |  |
| `grafana.doku-lab.net` | 192.168.0.21 |  |  |
| `headlamp.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/headlamp/values.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/headlamp/values.yaml) |
| `home.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/homepage/access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/homepage/access.yaml) |
| `homeassistant.doku-lab.net` | 192.168.0.21 |  |  |
| `homeassistant.home.arpa` | 192.168.0.91 | home-assistant-01 |  |
| `homepage.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/homepage/access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/homepage/access.yaml) |
| `hubble.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/hubble/access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/hubble/access.yaml) |
| `jellyfin.doku-lab.net` | 192.168.0.21 |  | [`services/media/access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/media/access.yaml) |
| `logs.doku-lab.net` | 192.168.0.21 |  |  |
| `media.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/media/access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/media/access.yaml) |
| `metrics.doku-lab.net` | 192.168.0.21 |  |  |
| `netbox.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/netbox/access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/netbox/access.yaml) |
| `openproject.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/openproject/access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/openproject/access.yaml) |
| `pbs.doku-lab.net` | 192.168.0.21 |  |  |
| `penpot.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/penpot/access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/penpot/access.yaml) |
| `pfsense.doku-lab.net` | 192.168.0.21 |  |  |
| `phase.doku-lab.net` | 192.168.0.21 |  |  |
| `plex.doku-lab.net` | 192.168.0.21 |  |  |
| `pve-compute.doku-lab.net` | 192.168.0.21 |  |  |
| `pve-core.doku-lab.net` | 192.168.0.21 |  |  |
| `pve-infra.doku-lab.net` | 192.168.0.21 |  |  |
| `pve-lab.doku-lab.net` | 192.168.0.21 |  |  |
| `pve-management.doku-lab.net` | 192.168.0.21 |  |  |
| `qbit.doku-lab.net` | 192.168.0.21 |  |  |
| `s3.doku-lab.net` | 192.168.0.21 |  | [`services/openproject/values.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/openproject/values.yaml) |
| `seerr.doku-lab.net` | 192.168.0.21 |  | [`services/media/access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/media/access.yaml) |
| `switch.doku-lab.net` | 192.168.0.21 |  |  |
| `truenas.doku-lab.net` | 192.168.0.21 |  |  |
| `vault.doku-lab.net` | 192.168.0.21 |  |  |
| `vulnerability-api.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/vulnerability-lookup/access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/vulnerability-lookup/access.yaml) |
| `vulnerability.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/vulnerability-lookup/access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/vulnerability-lookup/access.yaml) |
| `wiki.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/wiki/access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/wiki/access.yaml) |
| `windmill.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/windmill/access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/windmill/access.yaml) |
<!-- map:names:end -->

Addresses, ranges and prefixes: [infrastructure inventory](/docs/reference/infrastructure-inventory) ("Networks",
"Addresses"). Known network problem: see [operations](/docs/hubs/operations).
