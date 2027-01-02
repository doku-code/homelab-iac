---
title: Service catalog
description: 'Every service of the platform: its site, where it runs, what signs people in and where its data lives.'
published: true
tags:
- guide
- current
- map
- services
- k3s
editor: markdown
date: '2026-11-25T00:00:00.000Z'
dateCreated: '2026-11-25T00:00:00.000Z'
---

# Service catalog

> **ID:** GUIDE-map-services · **Type:** guide · **Status:** current · **Updated:** 2026-11-25 · **Source:** Homelab/homelab-iac · commit [f8fac9863db1](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f8fac9863db1d85688ca9bee58454b9605b96961/docs/hubs/service-catalog.md) · `docs/hubs/service-catalog.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/hubs/service-catalog.md)
>
> **Related:** [Platform architecture](/docs/architecture/platform) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in)

## On k3s, under Argo CD

One row per Argo CD application ([`services/argocd/apps`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/)). One replica per service for
now. Argo CD itself is installed by `make argocd-deploy` from [`services/argocd`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/) and answers
on <https://argocd.doku-lab.net>.

<!-- map:services:start -->
| Service | Site | Namespace | Chart | Sign-in | Database |
|---|---|---|---|---|---|
| [authentik](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/) |  | `authentik` | manifests of this repository |  | shared PostgreSQL |
| [headlamp](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/headlamp/) | <https://headlamp.doku-lab.net> | `headlamp` | headlamp 0.46.0 | Authentik (OpenID Connect) |  |
| [homepage](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/homepage/) | <https://homepage.doku-lab.net>, <https://home.doku-lab.net> | `homepage` | manifests of this repository | Authentik, in front of the service |  |
| [ingress](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/ingress/) |  | `cert-manager` | cert-manager v1.21.3 |  |  |
| [monitoring](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/observability/) |  | `monitoring` | kube-state-metrics 9.1.1, alloy 1.16.0 |  |  |
| [netbox](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/netbox/) | <https://netbox.doku-lab.net> | `netbox` | netbox 8.3.107 | Authentik (OpenID Connect) | shared PostgreSQL |
| [openproject](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/openproject/) | <https://openproject.doku-lab.net>, <https://s3.doku-lab.net> | `openproject` | openproject 15.0.0 | Authentik identity over LDAP | shared PostgreSQL |
| [penpot](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/penpot/) | <https://penpot.doku-lab.net> | `penpot` | penpot 1.17.0 | Authentik (OpenID Connect) | shared PostgreSQL |
| [renovate](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/renovate/) |  | `renovate` | manifests of this repository |  |  |
| [scheduling](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/scheduling/) |  | `kube-system` | manifests of this repository |  |  |
| [storage](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/storage/) |  | `kube-system` | csi-driver-nfs 4.13.6 |  |  |
| [vulnerability-lookup](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/vulnerability-lookup/) | <https://vulnerability.doku-lab.net>, <https://vulnerability-api.doku-lab.net> | `vulnerability-lookup` | manifests of this repository | Authentik, in front of the service | shared PostgreSQL |
| [wiki](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/wiki/) | <https://wiki.doku-lab.net> | `wiki` | wiki 3.8.1 | Authentik (OpenID Connect) | shared PostgreSQL |
| [windmill](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/windmill/) | <https://windmill.doku-lab.net> | `windmill` | windmill 4.0.324 | Authentik (OpenID Connect) | shared PostgreSQL |
<!-- map:services:end -->

## Outside k3s

| Service | Where | Why not on k3s |
|---|---|---|
| PostgreSQL 18 with Patroni | `pg-01`, `pg-02`, `pg-03`; clients use 192.168.0.60 | The applications' data must not depend on the cluster that runs them ([ADR-015](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s)) |
| NFS volumes | `storage-01` | Same reason ([ADR-012](/docs/decisions/adr-012-external-nvme-storage-truenas-backups)) |
| DNS for the LAN, AdGuard Home | `dns-01`, `dns-02`; 192.168.0.20 | The cluster needs names to start |
| Forgejo runners | pool `ci-runner-02` (public repositories, fork pull requests; no credentials, no host path), trusted `ci-runner-01` (private repositories; the publication label, off by default), `deploy-runner-01` (gated deployments); [guide](/docs/guides/ci-runners) | Separated by trust ([ADR-014](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner), [ADR-025](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general)) |
| Tailscale subnet routers | `ts-router-01`, `ts-router-02` | Remote access must outlive the cluster |
| Phase, the secret store | `mgmt-secrets-01` | Needed to repair the cluster ([ADR-020](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k)) |
| Authentik, sign-on | `infra-identity-01` | Same; only its sign-in routes are on k3s |
| Vaultwarden, passwords | `mgmt-vault-01` | Same |
| VictoriaMetrics, Loki, Grafana | `infra-observability-01` | Must see the cluster's outage |
| Edge proxies | `infra-edge-01`, `infra-edge-02`; 192.168.0.21 | Front door of every name outside k3s |
| Network boot | `infra-provisioning-01` | Installs hosts ([ADR-036](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in)) |
| Garage (S3), Proxmox Backup Server | TrueNAS | Objects and backups |
| Home Assistant | `home-assistant-01` | Its own operating system |
| Jellyfin, Seerr, Radarr, Sonarr, Prowlarr | containers on `pve-core`, stopped | Parked ([guide](/docs/guides/media-stack)) |
| Forgejo, Nextcloud, Plex, qBittorrent | TrueNAS applications | Not part of the migration; reached through the edge proxy pair ([`edge.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/vars/edge.yml)) |

Which name leads where: [network and names](/docs/hubs/network-map). How a service is deployed:
[deployment map](/docs/hubs/deployment-map).
