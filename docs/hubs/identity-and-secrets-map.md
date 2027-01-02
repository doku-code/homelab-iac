---
title: Identity and secrets map
description: Who signs in where and through what, and which secret-store path feeds which deployment.
published: true
tags:
- guide
- current
- map
- identity
- secrets
- authentik
- phase
editor: markdown
date: '2026-11-25T00:00:00.000Z'
dateCreated: '2026-11-25T00:00:00.000Z'
---

# Identity and secrets map

> **ID:** GUIDE-map-identity · **Type:** guide · **Status:** current · **Updated:** 2026-11-25 · **Source:** Homelab/homelab-iac · commit [3b7dc74de0a4](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/3b7dc74de0a481ea73abc44abef07ed8f5b1c5ec/docs/hubs/identity-and-secrets-map.md) · `docs/hubs/identity-and-secrets-map.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/hubs/identity-and-secrets-map.md)
>
> **Related:** [Platform architecture](/docs/architecture/platform) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in)

## Sign-in

Authentik (<https://auth.doku-lab.net>) signs people in. Git owns the applications, clients and groups
([`services/authentik/blueprints`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/)); Authentik owns the people. A new service
with a web interface gets its blueprint in the change that deploys it; every service keeps its local administrator.

<!-- map:sign-in:start -->
| Blueprint | Application | How |
|---|---|---|
| [`homelab-access.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-access.yaml) |  | shared: groups, outpost |
| [`homelab-argocd.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-argocd.yaml) | <https://argocd.doku-lab.net> | OpenID Connect client |
| [`homelab-brand.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-brand.yaml) |  | shared: groups, outpost |
| [`homelab-garage.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-garage.yaml) | <https://garage.doku-lab.net> | Authentik in front of the service (forward auth) |
| [`homelab-grafana.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-grafana.yaml) | <https://grafana.doku-lab.net> | OpenID Connect client |
| [`homelab-headlamp.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-headlamp.yaml) | <https://headlamp.doku-lab.net> | OpenID Connect client |
| [`homelab-homepage.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-homepage.yaml) | <https://home.doku-lab.net> | Authentik in front of the service (forward auth) |
| [`homelab-hubble.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-hubble.yaml) | <https://hubble.doku-lab.net> | Authentik in front of the service (forward auth) |
| [`homelab-media.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-media.yaml) | <https://media.doku-lab.net> | Authentik in front of the service (forward auth) |
| [`homelab-netbox.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-netbox.yaml) | <https://netbox.doku-lab.net> | OpenID Connect client |
| [`homelab-openproject.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-openproject.yaml) | <https://openproject.doku-lab.net> | LDAP provider and its outpost (the application asks over LDAPS) |
| [`homelab-outpost.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-outpost.yaml) |  | shared: groups, outpost |
| [`homelab-pbs.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-pbs.yaml) | <https://pbs.doku-lab.net> | OpenID Connect client |
| [`homelab-penpot.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-penpot.yaml) | <https://penpot.doku-lab.net> | OpenID Connect client |
| [`homelab-proxmox.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-proxmox.yaml) | <https://pve-management.doku-lab.net> | OpenID Connect client |
| [`homelab-vulnerability-lookup.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-vulnerability-lookup.yaml) | <https://vulnerability.doku-lab.net> | Authentik in front of the service (forward auth) |
| [`homelab-wiki.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-wiki.yaml) | <https://wiki.doku-lab.net> | OpenID Connect client |
| [`homelab-windmill.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/blueprints/homelab-windmill.yaml) | <https://windmill.doku-lab.net> | OpenID Connect client |
<!-- map:sign-in:end -->

Check after a change: `scripts/secrets.py run /authentik -- make sso-check`.

## Secrets

Secrets live in Phase and are read through [`scripts/secrets.py`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/scripts/secrets.py), which puts them in the
environment of one command; they are never written to Git, to a plan or to a log. An age-encrypted recovery bundle
holds the paths needed to rebuild from nothing ([ADR-004](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap)).
The table lists paths, never values.

<!-- map:secret-paths:start -->
| Path in the secret store | Read by |
|---|---|
| `/` | `make homepage-deploy`, `make netbox-discover`, `make observability-configure` |
| `/access-point` | `make observability-agents` |
| `/authentik` | `make argocd-deploy`, `make authentik-deploy`, `make authentik-status`, `make headlamp-deploy`, `make homepage-pbs-token-check`, `make netbox-deploy`, `make observability-configure`, `make openproject-deploy`, `make openproject-secrets`, `make pbs-configure`, `make penpot-deploy`, `make penpot-secrets`, `make proxmox-sso`, `make sso-check`, `make wiki-configure`, `make windmill-sso` |
| `/deploy-runner` | `make deploy-runner-configure` |
| `/dns` | `make dns-configure` |
| `/forgejo-backup` | `make forgejo-inventory`, `make forgejo-restore-exercise` |
| `/forgejo-packages` | `make sdk-release-upload` |
| `/forgejo-runner/ci-runner-02` | `make ci-runner-pool-configure` |
| `/forgejo-runner/connections` | `make ci-runner-configure` |
| `/forgejo-runner/publish` | `make ci-runner-configure` |
| `/forgejo-runner/registry` | `make ci-runner-configure`, `make ci-runner-pool-configure` |
| `/garage` | `make garage-buckets-apply`, `make garage-buckets-plan`, `make observability-agents`, `make penpot-restore-cleanup`, `make penpot-restore-exercise`, `make truenas-apply`, `make truenas-plan` |
| `/garage-selftest` | `make garage-selftest` |
| `/home-assistant` | `make home-assistant-config`, `make home-assistant-config-status` |
| `/homepage` | `make homepage-deploy`, `make homepage-pbs-token-check`, `make media-connect` |
| `/ingress` | `make edge-configure`, `make ingress-certs-deploy`, `make ingress-tls-deploy` |
| `/k3s` | `make k3s-cluster-configure`, `make k3s-etcd-snapshot-s3-check` |
| `/kiosk` | `make kiosk-configure`, `make observability-configure` |
| `/media` | `make homepage-jellyfin-key`, `make media-configure`, `make media-connect` |
| `/monitoring` | `make observability-configure` |
| `/netbox` | `make netbox-apply`, `make netbox-autosync`, `make netbox-deploy`, `make netbox-docs`, `make netbox-export`, `make netbox-identities`, `make netbox-inventory`, `make netbox-machine`, `make netbox-plan`, `make netbox-prune`, `make netbox-repurpose`, `make os-patching-report`, `make topology-model-print`, `make windmill-bootstrap` |
| `/openproject` | `make openproject-deploy`, `make openproject-secrets` |
| `/pbs` | `make homepage-pbs-token`, `make pbs-config-backup`, `make pbs-configure`, `make pbs-forget-check`, `make pbs-iso`, `make pbs-key-check`, `make pbs-keys`, `make pbs-proxmox-apply`, `make pbs-proxmox-plan`, `make pbs-proxmox-plan-api`, `make pbs-restore-test` |
| `/penpot` | `make penpot-admin`, `make penpot-deploy`, `make penpot-persistence-check`, `make penpot-restore-exercise`, `make penpot-secrets`, `make penpot-session-validate`, `make penpot-sessions-configure` |
| `/phase` | `make phase-configure` |
| `/postgresql` | `make authentik-deploy`, `make garage-restore-exercise`, `make media-configure`, `make netbox-deploy`, `make observability-configure`, `make openproject-deploy`, `make openproject-secrets`, `make penpot-deploy`, `make penpot-restore-exercise`, `make penpot-secrets`, `make phase-configure`, `make postgresql-backup-configure`, `make postgresql-backup-secrets`, `make postgresql-configure`, `make postgresql-restore-drill`, `make postgresql-upgrade`, `make vaultwarden-configure`, `make vulnerability-lookup-deploy`, `make wiki-deploy`, `make windmill-deploy` |
| `/provisioning` | `make provisioning-configure`, `make provisioning-publish` |
| `/pve-management` | `make home-assistant-apply`, `make home-assistant-plan`, `make media-audit`, `make netbox-autosync`, `make netbox-discover`, `make pbs-capacity`, `make pbs-proxmox-plan-api`, `make pve-media-apply`, `make pve-media-plan`, `make pve-media-storage-import`, `make pve-media-storage-plan` |
| `/renovate` | `make renovate-deploy`, `make renovate-secret` |
| `/switch` | `make observability-agents` |
| `/truenas` | `make forgejo-inventory`, `make forgejo-restore-cleanup`, `make forgejo-restore-exercise`, `make forgejo-restore-survey`, `make garage-replica-hold`, `make garage-replica-release`, `make garage-restore-cleanup`, `make garage-restore-exercise`, `make observability-deploy`, `make truenas-apply`, `make truenas-plan`, `make truenas-storage-apply`, `make truenas-storage-plan`, `make truenas-vms-plan` |
| `/vulnerability-lookup` | `make vulnerability-lookup-deploy` |
| `/wiki` | `make wiki-browser-check`, `make wiki-configure`, `make wiki-deploy`, `make wiki-markdown`, `make wiki-markdown-apply`, `make wiki-markdown-restore`, `make wiki-rerender-apply`, `make wiki-sync`, `make wiki-theme`, `make wiki-theme-apply`, `make wiki-verify` |
| `/windmill` | `make windmill-bootstrap`, `make windmill-push`, `make windmill-sso` |
<!-- map:secret-paths:end -->

## Credentials that are deliberately narrow

- The OpenTofu token on Proxmox cannot delete files from a datastore.
- The validation runner holds no infrastructure credential ([ADR-008](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only)).
- NetBox holds no credential at all ([ADR-016](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f)).
