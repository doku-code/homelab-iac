---
id: GUIDE-map-deployment
title: "Deployment map"
summary: "What deploys what: the OpenTofu root of each guest, the playbook that configures it and the Argo CD application of each service."
type: guide
status: current
importance: 4
created: 2026-11-25
updated: 2026-11-25
tags: [map, deployment, opentofu, ansible, argocd]
nav_order: 5
related: [ARCH-platform, GUIDE-handoff]
related_decisions: [ADR-003, ADR-011, ADR-014]
source_paths: [scripts/docs-maps.py]
---

# Deployment map

Three steps, each with its own tool, all started from the operator workstation through Make targets that ask for an
explicit approval variable. Plan before apply; nothing is applied by CI except the gated deployments of the
deployment runner.

```mermaid
flowchart LR
  tofu["OpenTofu root<br/>make x-plan, x-apply"] --> guest["Guest on Proxmox"]
  guest --> ansible["Ansible playbook<br/>make x-configure"]
  ansible --> ready["Configured machine"]
  git["Merge to main"] --> argo["Argo CD"]
  secret["make x-deploy<br/>Secrets from Phase"] --> argo
  argo --> service["Service on k3s"]
```

## Guests: OpenTofu roots

State lives only on the workstation, one writer at a time. The legacy roots under `terraform/stacks/` that are not
listed here describe guests that are gone: never apply them.

<!-- map:roots:start -->
| OpenTofu root | Guests | Make targets, in order | Configured by |
|---|---|---|---|
| [`terraform/stacks/deploy-runner`](../../terraform/stacks/deploy-runner) | deploy-runner-01 | `make deploy-runner-check`, `make deploy-runner-plan`, `make deploy-runner-apply`, `make deploy-runner-configure` | [`configure-deploy-runner.yml`](../../ansible/playbooks/configure-deploy-runner.yml) |
| [`terraform/stacks/ci-runner`](../../terraform/stacks/ci-runner) | ci-runner-01 | `make ci-runner-check`, `make ci-runner-plan`, `make ci-runner-apply`, `make ci-runner-configure` | [`configure-ci-runner.yml`](../../ansible/playbooks/configure-ci-runner.yml) |
| [`terraform/stacks/ci-runner-pool`](../../terraform/stacks/ci-runner-pool) | not applied yet | `make ci-runner-pool-check`, `make ci-runner-pool-plan`, `make ci-runner-pool-apply`, `make ci-runner-pool-configure` | [`configure-ci-runner.yml`](../../ansible/playbooks/configure-ci-runner.yml) |
| [`terraform/stacks/validation-guest`](../../terraform/stacks/validation-guest) |  | `make validation-guest-check`, `make validation-guest-plan`, `make validation-guest-apply`, `make validation-guest-configure` | [`configure-validation-guest.yml`](../../ansible/playbooks/configure-validation-guest.yml) |
| [`terraform/stacks/agent-compute`](../../terraform/stacks/agent-compute) |  | `make agent-compute-check`, `make agent-compute-plan`, `make agent-compute-apply`, `make agent-compute-configure` | [`configure-agent-compute.yml`](../../ansible/playbooks/configure-agent-compute.yml) |
| [`terraform/stacks/kiosk`](../../terraform/stacks/kiosk) |  | `make kiosk-check`, `make kiosk-plan`, `make kiosk-apply`, `make kiosk-configure` | [`configure-kiosk.yml`](../../ansible/playbooks/configure-kiosk.yml) |
| [`terraform/stacks/provisioning`](../../terraform/stacks/provisioning) | not applied yet | `make provisioning-check`, `make provisioning-plan`, `make provisioning-apply`, `make provisioning-configure` | [`configure-provisioning.yml`](../../ansible/playbooks/configure-provisioning.yml) |
| [`terraform/stacks/k3s`](../../terraform/stacks/k3s) | k3s-server-01, k3s-server-02, k3s-server-03 | `make k3s-cluster-check`, `make k3s-cluster-plan`, `make k3s-cluster-apply`, `make k3s-cluster-configure` | [`configure-k3s.yml`](../../ansible/playbooks/configure-k3s.yml) |
| [`terraform/stacks/storage`](../../terraform/stacks/storage) | storage-01 | `make storage-check`, `make storage-plan`, `make storage-apply`, `make storage-configure` | [`configure-storage.yml`](../../ansible/playbooks/configure-storage.yml) |
| [`terraform/stacks/postgresql`](../../terraform/stacks/postgresql) | pg-01, pg-02, pg-03 | `make postgresql-check`, `make postgresql-plan`, `make postgresql-apply`, `make postgresql-configure` | [`configure-postgresql.yml`](../../ansible/playbooks/configure-postgresql.yml) |
| [`terraform/stacks/dns`](../../terraform/stacks/dns) | dns-01, dns-02 | `make dns-check`, `make dns-plan`, `make dns-apply`, `make dns-configure` | [`configure-dns.yml`](../../ansible/playbooks/configure-dns.yml) |
| [`terraform/stacks/edge`](../../terraform/stacks/edge) | infra-edge-01, infra-edge-02 | `make edge-check`, `make edge-plan`, `make edge-apply`, `make edge-configure` | [`configure-edge.yml`](../../ansible/playbooks/configure-edge.yml) |
| [`terraform/stacks/phase`](../../terraform/stacks/phase) | mgmt-secrets-01 | `make phase-check`, `make phase-plan`, `make phase-apply`, `make phase-configure` | [`configure-phase.yml`](../../ansible/playbooks/configure-phase.yml) |
| [`terraform/stacks/vaultwarden`](../../terraform/stacks/vaultwarden) | mgmt-vault-01 | `make vaultwarden-check`, `make vaultwarden-plan`, `make vaultwarden-apply`, `make vaultwarden-configure` | [`configure-vaultwarden.yml`](../../ansible/playbooks/configure-vaultwarden.yml) |
| [`terraform/stacks/authentik`](../../terraform/stacks/authentik) | infra-identity-01 | `make authentik-check`, `make authentik-plan`, `make authentik-apply` |  |
| [`terraform/stacks/observability`](../../terraform/stacks/observability) | infra-observability-01 | `make observability-check`, `make observability-plan`, `make observability-apply`, `make observability-configure` | [`configure-observability.yml`](../../ansible/playbooks/configure-observability.yml) |
| [`terraform/stacks/media`](../../terraform/stacks/media) | jellyfin, seerr, radarr, sonarr, prowlarr | `make media-check`, `make media-plan`, `make media-apply`, `make media-configure` | [`configure-media.yml`](../../ansible/playbooks/configure-media.yml) |
| [`terraform/stacks/home-assistant`](../../terraform/stacks/home-assistant) | home-assistant-01 | `make home-assistant-check`, `make home-assistant-plan`, `make home-assistant-apply` |  |
<!-- map:roots:end -->

Also configured by Ansible, without a root of their own yet: the two Tailscale routers
([`configure-tailscale-routers.yml`](../../ansible/playbooks/configure-tailscale-routers.yml)) and the metrics and
log agent of every VM (`make observability-agents`).

## Services: Argo CD applications

A change merged to `main` is applied by Argo CD. The Make target is only needed the first time and when a Secret
changes: it writes the Secrets from the secret store, then hands the application to Argo CD.

<!-- map:applications:start -->
| Argo CD application | Values and manifests | Writes the Secrets, hands over to Argo CD | Secret store paths |
|---|---|---|---|
| [authentik](../../services/argocd/apps/authentik.yaml) | [`services/authentik`](../../services/authentik) | `make authentik-deploy` | `/authentik`, `/postgresql` |
| [headlamp](../../services/argocd/apps/headlamp.yaml) | [`services/headlamp`](../../services/headlamp) | `make headlamp-deploy` | `/authentik` |
| [homepage](../../services/argocd/apps/homepage.yaml) | [`services/homepage`](../../services/homepage) | `make homepage-deploy` | `/`, `/homepage` |
| [ingress](../../services/argocd/apps/ingress.yaml) | [`services/ingress`](../../services/ingress) | nothing: Argo CD needs no Secret for it |  |
| [monitoring](../../services/argocd/apps/monitoring.yaml) | [`services/observability`](../../services/observability) | `make observability-deploy` | `/truenas` |
| [netbox](../../services/argocd/apps/netbox.yaml) | [`services/netbox`](../../services/netbox) | `make netbox-deploy` | `/netbox`, `/postgresql`, `/authentik` |
| [openproject](../../services/argocd/apps/openproject.yaml) | [`services/openproject`](../../services/openproject) | `make openproject-deploy` | `/openproject`, `/postgresql`, `/authentik` |
| [penpot](../../services/argocd/apps/penpot.yaml) | [`services/penpot`](../../services/penpot) | `make penpot-deploy` | `/penpot`, `/postgresql`, `/authentik` |
| [renovate](../../services/argocd/apps/renovate.yaml) | [`services/renovate`](../../services/renovate) | `make renovate-deploy` | `/renovate` |
| [scheduling](../../services/argocd/apps/scheduling.yaml) | [`services/scheduling`](../../services/scheduling) | `make scheduling-deploy` |  |
| [storage](../../services/argocd/apps/storage.yaml) | [`services/storage`](../../services/storage) | nothing: Argo CD needs no Secret for it |  |
| [vulnerability-lookup](../../services/argocd/apps/vulnerability-lookup.yaml) | [`services/vulnerability-lookup`](../../services/vulnerability-lookup) | `make vulnerability-lookup-deploy` | `/vulnerability-lookup`, `/postgresql` |
| [wiki](../../services/argocd/apps/wiki.yaml) | [`services/wiki`](../../services/wiki) | `make wiki-deploy` | `/wiki`, `/postgresql` |
| [windmill](../../services/argocd/apps/windmill.yaml) | [`services/windmill`](../../services/windmill) | `make windmill-deploy` | `/postgresql` |
<!-- map:applications:end -->
