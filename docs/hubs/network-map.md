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

> **ID:** GUIDE-map-network · **Type:** guide · **Status:** current · **Updated:** 2026-11-25 · **Source:** Homelab/homelab-iac · commit [f8fac9863db1](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f8fac9863db1d85688ca9bee58454b9605b96961/docs/hubs/network-map.md) · `docs/hubs/network-map.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/hubs/network-map.md)
>
> **Related:** [Infrastructure inventory](/docs/reference/infrastructure-inventory) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f)

One LAN, 192.168.0.0/24, behind pfSense (changed only on the operator's go). The DNS pair answers the names below. A name
whose application runs on k3s points at the cluster's shared address; every other name points at the edge pair.

::block-diagram
```mermaid
flowchart LR
  client["A machine on the LAN"] -->|asks a name| dns["192.168.0.20<br/>dns-01 or dns-02"]
  client -->|HTTPS| vip["192.168.0.45<br/>Traefik on k3s"]
  client -->|HTTPS| edge["192.168.0.21<br/>edge proxy pair"]
  vip --> svc["Applications on k3s"]
  edge --> outside["Forgejo, TrueNAS, Proxmox hosts, Phase,<br/>Authentik, Grafana, Home Assistant"]
  internet["Internet"] -->|Cloudflare tunnel| edge
```
::
````

## Names answered on the LAN

From [`ansible/vars/dns.yml`](../../ansible/vars/dns.yml) (`make dns-configure` writes it to AdGuard Home); the route
is the file that names the host for Traefik.

<!-- map:names:start -->
| Name | LAN answer | Answered by | Route |
|---|---|---|---|
| `adguard.doku-lab.net` | 192.168.0.20 | dns-01 or dns-02 (AdGuard Home, shared address) |  |
| `argocd.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/argocd/access.yaml`](../../services/argocd/access.yaml) |
| `auth.doku-lab.net` | 192.168.0.21 |  |  |
| `cloud.doku-lab.net` | 192.168.0.21 |  |  |
| `dropper.doku-lab.net` | 192.168.0.21 |  |  |
| `garage.doku-lab.net` | 192.168.0.21 |  |  |
| `git.doku-lab.net` | 192.168.0.21 |  |  |
| `grafana.doku-lab.net` | 192.168.0.21 |  |  |
| `headlamp.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/headlamp/values.yaml`](../../services/headlamp/values.yaml) |
| `home.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/homepage/access.yaml`](../../services/homepage/access.yaml) |
| `homeassistant.doku-lab.net` | 192.168.0.21 |  |  |
| `homeassistant.home.arpa` | 192.168.0.91 | home-assistant-01 |  |
| `homepage.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/homepage/access.yaml`](../../services/homepage/access.yaml) |
| `hubble.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/hubble/access.yaml`](../../services/hubble/access.yaml) |
| `jellyfin.doku-lab.net` | 192.168.0.21 |  | [`services/media/access.yaml`](../../services/media/access.yaml) |
| `logs.doku-lab.net` | 192.168.0.21 |  |  |
| `media.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/media/access.yaml`](../../services/media/access.yaml) |
| `metrics.doku-lab.net` | 192.168.0.21 |  |  |
| `netbox.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/netbox/access.yaml`](../../services/netbox/access.yaml) |
| `openproject.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/openproject/access.yaml`](../../services/openproject/access.yaml) |
| `pbs.doku-lab.net` | 192.168.0.21 |  |  |
| `penpot.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/penpot/access.yaml`](../../services/penpot/access.yaml) |
| `pfsense.doku-lab.net` | 192.168.0.21 |  |  |
| `phase.doku-lab.net` | 192.168.0.21 |  |  |
| `plex.doku-lab.net` | 192.168.0.21 |  |  |
| `pve-compute.doku-lab.net` | 192.168.0.21 |  |  |
| `pve-core.doku-lab.net` | 192.168.0.21 |  |  |
| `pve-lab.doku-lab.net` | 192.168.0.21 |  |  |
| `pve-management.doku-lab.net` | 192.168.0.21 |  |  |
| `qbit.doku-lab.net` | 192.168.0.21 |  |  |
| `s3.doku-lab.net` | 192.168.0.21 |  | [`services/openproject/values.yaml`](../../services/openproject/values.yaml) |
| `seerr.doku-lab.net` | 192.168.0.21 |  | [`services/media/access.yaml`](../../services/media/access.yaml) |
| `switch.doku-lab.net` | 192.168.0.21 |  |  |
| `truenas.doku-lab.net` | 192.168.0.21 |  |  |
| `vault.doku-lab.net` | 192.168.0.21 |  |  |
| `vulnerability-api.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/vulnerability-lookup/access.yaml`](../../services/vulnerability-lookup/access.yaml) |
| `vulnerability.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/vulnerability-lookup/access.yaml`](../../services/vulnerability-lookup/access.yaml) |
| `wiki.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/wiki/access.yaml`](../../services/wiki/access.yaml) |
| `windmill.doku-lab.net` | 192.168.0.45 | Traefik on k3s (shared address) | [`services/windmill/access.yaml`](../../services/windmill/access.yaml) |
<!-- map:names:end -->

Addresses, ranges and prefixes: [infrastructure inventory](../reference/infrastructure-inventory.md) ("Networks",
"Addresses"). Known network problem: see [operations](operations.md).
