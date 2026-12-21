---
title: Deployment map
description: 'What deploys what: the OpenTofu root of each guest, the playbook that configures it and the Argo CD application of each service.'
published: true
tags:
- guide
- current
- map
- deployment
- opentofu
- ansible
- argocd
editor: markdown
date: '2026-11-25T00:00:00.000Z'
dateCreated: '2026-11-25T00:00:00.000Z'
---

# Deployment map

> **ID:** GUIDE-map-deployment · **Type:** guide · **Status:** current · **Updated:** 2026-11-25 · **Source:** Homelab/homelab-iac · commit [f65a191d4c08](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f65a191d4c082c18e694ff03982ddbad2b918161/docs/hubs/deployment-map.md) · `docs/hubs/deployment-map.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/hubs/deployment-map.md)
>
> **Related:** [Target homelab platform architecture](/docs/architecture/platform) · [Current handoff and next steps](/docs/handoff) · [ADR-003: OpenTofu for new infrastructure](/docs/decisions/adr-003-opentofu-for-new-infrastructure) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-014: Dedicated Forgejo deployment runner](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner)

Three steps, each with its own tool, all started from the operator workstation through Make targets that ask for an
explicit approval variable. Plan before apply; nothing is applied by CI except the gated deployments of the
deployment runner.

::block-diagram
```mermaid
flowchart LR
  tofu["OpenTofu root<br/>make x-plan, x-apply"] --> guest["Guest on Proxmox"]
  guest --> ansible["Ansible playbook<br/>make x-configure"]
  ansible --> ready["Configured machine"]
  git["Merge to main"] --> argo["Argo CD"]
  secret["make x-deploy<br/>Secrets from Phase"] --> argo
  argo --> service["Service on k3s"]
```
::

## Guests: OpenTofu roots

State lives only on the workstation, one writer at a time. The legacy roots under `terraform/stacks/` that are not
listed here describe guests that are gone: never apply them.

<!-- map:roots:start -->
| OpenTofu root | Guests | Make targets, in order | Configured by |
|---|---|---|---|
| [`terraform/stacks/pve-management-control`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/pve-management-control/) | mgmt-control-01 | `make mgmt-check`, `make mgmt-plan`, `make mgmt-apply`, `make mgmt-configure` | [`configure-mgmt-control.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-mgmt-control.yml) |
| [`terraform/stacks/deploy-runner`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/deploy-runner/) | deploy-runner-01 | `make deploy-runner-check`, `make deploy-runner-plan`, `make deploy-runner-apply`, `make deploy-runner-configure` | [`configure-deploy-runner.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-deploy-runner.yml) |
| [`terraform/stacks/ci-runner`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/ci-runner/) | ci-runner-01 | `make ci-runner-check`, `make ci-runner-plan`, `make ci-runner-apply`, `make ci-runner-configure` | [`configure-ci-runner.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-ci-runner.yml) |
| [`terraform/stacks/ci-runner-pool`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/ci-runner-pool/) | not applied yet | `make ci-runner-pool-check`, `make ci-runner-pool-plan`, `make ci-runner-pool-apply`, `make ci-runner-pool-configure` | [`configure-ci-runner.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-ci-runner.yml) |
| [`terraform/stacks/validation-guest`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/validation-guest/) |  | `make validation-guest-check`, `make validation-guest-plan`, `make validation-guest-apply`, `make validation-guest-configure` | [`configure-validation-guest.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-validation-guest.yml) |
| [`terraform/stacks/agent-compute`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/agent-compute/) |  | `make agent-compute-check`, `make agent-compute-plan`, `make agent-compute-apply`, `make agent-compute-configure` | [`configure-agent-compute.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-agent-compute.yml) |
| [`terraform/stacks/kiosk`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/kiosk/) |  | `make kiosk-check`, `make kiosk-plan`, `make kiosk-apply`, `make kiosk-configure` | [`configure-kiosk.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-kiosk.yml) |
| [`terraform/stacks/k3s`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/k3s/) | k3s-server-01, k3s-server-02, k3s-server-03 | `make k3s-cluster-check`, `make k3s-cluster-plan`, `make k3s-cluster-apply`, `make k3s-cluster-configure` | [`configure-k3s.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-k3s.yml) |
| [`terraform/stacks/storage`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/storage/) | storage-01 | `make storage-check`, `make storage-plan`, `make storage-apply`, `make storage-configure` | [`configure-storage.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-storage.yml) |
| [`terraform/stacks/postgresql`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/postgresql/) | pg-01, pg-02, pg-03 | `make postgresql-check`, `make postgresql-plan`, `make postgresql-apply`, `make postgresql-configure` | [`configure-postgresql.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-postgresql.yml) |
| [`terraform/stacks/dns`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/dns/) | dns-01, dns-02 | `make dns-check`, `make dns-plan`, `make dns-apply`, `make dns-configure` | [`configure-dns.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-dns.yml) |
| [`terraform/stacks/edge`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/edge/) | infra-edge-01, infra-edge-02 | `make edge-check`, `make edge-plan`, `make edge-apply`, `make edge-configure` | [`configure-edge.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-edge.yml) |
| [`terraform/stacks/phase`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/phase/) | mgmt-secrets-01 | `make phase-check`, `make phase-plan`, `make phase-apply`, `make phase-configure` | [`configure-phase.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-phase.yml) |
| [`terraform/stacks/vaultwarden`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/vaultwarden/) | mgmt-vault-01 | `make vaultwarden-check`, `make vaultwarden-plan`, `make vaultwarden-apply`, `make vaultwarden-configure` | [`configure-vaultwarden.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-vaultwarden.yml) |
| [`terraform/stacks/authentik`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/authentik/) | infra-identity-01 | `make authentik-check`, `make authentik-plan`, `make authentik-apply` |  |
| [`terraform/stacks/observability`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/observability/) | infra-observability-01 | `make observability-check`, `make observability-plan`, `make observability-apply`, `make observability-configure` | [`configure-observability.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-observability.yml) |
| [`terraform/stacks/media`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/media/) | jellyfin, seerr, radarr, sonarr, prowlarr | `make media-check`, `make media-plan`, `make media-apply`, `make media-configure` | [`configure-media.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-media.yml) |
| [`terraform/stacks/home-assistant`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/home-assistant/) | home-assistant-01 | `make home-assistant-check`, `make home-assistant-plan`, `make home-assistant-apply` |  |
<!-- map:roots:end -->

Also configured by Ansible, without a root of their own yet: the two Tailscale routers
([`configure-tailscale-routers.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/playbooks/configure-tailscale-routers.yml)) and the metrics and
log agent of every VM (`make observability-agents`).

## Services: Argo CD applications

A change merged to `main` is applied by Argo CD. The Make target is only needed the first time and when a Secret
changes: it writes the Secrets from the secret store, then hands the application to Argo CD.

<!-- map:applications:start -->
| Argo CD application | Values and manifests | Writes the Secrets, hands over to Argo CD | Secret store paths |
|---|---|---|---|
| [authentik](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/authentik.yaml) | [`services/authentik`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/authentik/) | `make authentik-deploy` | `/authentik`, `/postgresql` |
| [headlamp](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/headlamp.yaml) | [`services/headlamp`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/headlamp/) | `make headlamp-deploy` | `/authentik` |
| [homepage](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/homepage.yaml) | [`services/homepage`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/homepage/) | `make homepage-deploy` | `/`, `/homepage` |
| [ingress](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/ingress.yaml) | [`services/ingress`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/ingress/) | nothing: Argo CD needs no Secret for it |  |
| [monitoring](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/monitoring.yaml) | [`services/observability`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/observability/) | `make observability-deploy` | `/truenas` |
| [netbox](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/netbox.yaml) | [`services/netbox`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/netbox/) | `make netbox-deploy` | `/netbox`, `/postgresql`, `/authentik` |
| [openproject](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/openproject.yaml) | [`services/openproject`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/openproject/) | `make openproject-deploy` | `/openproject`, `/postgresql`, `/authentik` |
| [penpot](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/penpot.yaml) | [`services/penpot`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/penpot/) | `make penpot-deploy` | `/penpot`, `/postgresql`, `/authentik` |
| [renovate](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/renovate.yaml) | [`services/renovate`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/renovate/) | `make renovate-deploy` | `/renovate` |
| [scheduling](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/scheduling.yaml) | [`services/scheduling`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/scheduling/) | `make scheduling-deploy` |  |
| [storage](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/storage.yaml) | [`services/storage`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/storage/) | nothing: Argo CD needs no Secret for it |  |
| [vulnerability-lookup](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/vulnerability-lookup.yaml) | [`services/vulnerability-lookup`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/vulnerability-lookup/) | `make vulnerability-lookup-deploy` | `/vulnerability-lookup`, `/postgresql` |
| [wiki](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/wiki.yaml) | [`services/wiki`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/wiki/) | `make wiki-deploy` | `/wiki`, `/postgresql` |
| [windmill](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/windmill.yaml) | [`services/windmill`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/windmill/) | `make windmill-deploy` | `/postgresql` |
<!-- map:applications:end -->
