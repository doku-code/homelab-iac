---
id: GUIDE-map-services
title: "Service catalog"
summary: "Every service of the platform: its site, where it runs, what signs people in and where its data lives."
type: guide
status: current
importance: 4
created: 2026-11-25
updated: 2026-11-25
tags: [map, services, k3s]
nav_order: 3
related: [ARCH-platform]
related_decisions: [ADR-011, ADR-017]
source_paths: [scripts/docs-maps.py]
---

# Service catalog

## On k3s, under Argo CD

One row per Argo CD application ([`services/argocd/apps`](../../services/argocd/apps)). One replica per service for
now. Argo CD itself is installed by `make argocd-deploy` from [`services/argocd`](../../services/argocd) and answers
on <https://argocd.doku-lab.net>.

<!-- map:services:start -->
| Service | Site | Namespace | Chart | Sign-in | Database |
|---|---|---|---|---|---|
| [authentik](../../services/authentik) |  | `authentik` | manifests of this repository |  | shared PostgreSQL |
| [headlamp](../../services/headlamp) | <https://headlamp.doku-lab.net> | `headlamp` | headlamp 0.46.0 | Authentik (OpenID Connect) |  |
| [homepage](../../services/homepage) | <https://homepage.doku-lab.net>, <https://home.doku-lab.net> | `homepage` | manifests of this repository | Authentik, in front of the service |  |
| [ingress](../../services/ingress) |  | `cert-manager` | cert-manager v1.21.3 |  |  |
| [monitoring](../../services/observability) |  | `monitoring` | kube-state-metrics 9.1.1, alloy 1.16.0 |  |  |
| [netbox](../../services/netbox) | <https://netbox.doku-lab.net> | `netbox` | netbox 8.3.107 | Authentik (OpenID Connect) | shared PostgreSQL |
| [openproject](../../services/openproject) | <https://openproject.doku-lab.net>, <https://s3.doku-lab.net> | `openproject` | openproject 15.0.0 | Authentik identity over LDAP | shared PostgreSQL |
| [penpot](../../services/penpot) | <https://penpot.doku-lab.net> | `penpot` | penpot 1.17.0 | Authentik (OpenID Connect) | shared PostgreSQL |
| [renovate](../../services/renovate) |  | `renovate` | manifests of this repository |  |  |
| [scheduling](../../services/scheduling) |  | `kube-system` | manifests of this repository |  |  |
| [storage](../../services/storage) |  | `kube-system` | csi-driver-nfs 4.13.6 |  |  |
| [vulnerability-lookup](../../services/vulnerability-lookup) | <https://vulnerability.doku-lab.net>, <https://vulnerability-api.doku-lab.net> | `vulnerability-lookup` | manifests of this repository | Authentik, in front of the service | shared PostgreSQL |
| [wiki](../../services/wiki) | <https://wiki.doku-lab.net> | `wiki` | wiki 3.8.1 | Authentik (OpenID Connect) | shared PostgreSQL |
| [windmill](../../services/windmill) | <https://windmill.doku-lab.net> | `windmill` | windmill 4.0.324 | Authentik (OpenID Connect) | shared PostgreSQL |
<!-- map:services:end -->

## Outside k3s

| Service | Where | Why not on k3s |
|---|---|---|
| PostgreSQL 18 with Patroni | `pg-01`, `pg-02`, `pg-03`; clients use 192.168.0.60 | The applications' data must not depend on the cluster that runs them ([ADR-015](../decisions/ADR-015-postgresql-runs-on-three-patroni-vms-outside-k3s.md)) |
| NFS volumes | `storage-01` | Same reason ([ADR-012](../decisions/ADR-012-external-nvme-storage-truenas-backups.md)) |
| DNS for the LAN, AdGuard Home | `dns-01`, `dns-02`; 192.168.0.20 | The cluster needs names to start |
| Forgejo runners | pool `ci-runner-02` (public repositories, fork pull requests; no credentials, no host path), trusted `ci-runner-01` (private repositories; the publication label, off by default), `deploy-runner-01` (gated deployments); [guide](../guides/ci-runners.md) | Separated by trust ([ADR-014](../decisions/ADR-014-dedicated-forgejo-deployment-runner.md), [ADR-025](../decisions/ADR-025-ci-execution-architecture-one-validation-label-on-a-general.md)) |
| Tailscale subnet routers | `ts-router-01`, `ts-router-02` | Remote access must outlive the cluster |
| Phase, the secret store | `mgmt-secrets-01` | Needed to repair the cluster ([ADR-020](../decisions/ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md)) |
| Authentik, sign-on | `infra-identity-01` | Same; only its sign-in routes are on k3s |
| Vaultwarden, passwords | `mgmt-vault-01` | Same |
| VictoriaMetrics, Loki, Grafana | `infra-observability-01` | Must see the cluster's outage |
| Edge proxies | `infra-edge-01`, `infra-edge-02`; 192.168.0.21 | Front door of every name outside k3s |
| Network boot | `infra-provisioning-01` | Installs hosts ([ADR-036](../decisions/ADR-036-bare-metal-provisioning-uses-the-official-proxmox-network-in.md)) |
| Garage (S3), Proxmox Backup Server | TrueNAS | Objects and backups |
| Home Assistant | `home-assistant-01` | Its own operating system |
| Jellyfin, Seerr, Radarr, Sonarr, Prowlarr | containers on `pve-core`, stopped | Parked ([guide](../guides/media-stack.md)) |
| Forgejo, Nextcloud, Plex, qBittorrent | TrueNAS applications | Not part of the migration; reached through the edge proxy pair ([`edge.yml`](../../ansible/vars/edge.yml)) |

Which name leads where: [network and names](network-map.md). How a service is deployed:
[deployment map](deployment-map.md).
