---
title: CI/CD map
description: The Forgejo workflows, what starts them, which runner executes them and the checks they run.
published: true
tags:
- guide
- current
- map
- ci
- forgejo
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-11-25T00:00:00.000Z'
---

# CI/CD map

> **ID:** GUIDE-map-ci-cd · **Type:** guide · **Status:** current · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [ad5d45692393](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/ad5d456923939f359303a47c43f7b7b17144bbd2/docs/hubs/ci-cd-map.md) · `docs/hubs/ci-cd-map.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/hubs/ci-cd-map.md)
>
> **Related:** [Target homelab platform architecture](/docs/architecture/platform) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [ADR-014: Dedicated Forgejo deployment runner](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner)

Runners, separated by trust ([ADR-025](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general),
[guide](/docs/guides/ci-runners)): the pool runner `ci-runner-02` takes every registration a fork pull request can
reach (homelab-iac and the organizations; label `validation`, and the older labels such as `homelab-iac`), with no
infrastructure credential and no host path; the trusted `ci-runner-01` serves the private repositories, and its
second process (label `homelab-publish`, this repository only, off unless the lead starts it for a dispatch) is the
one place a job may mount the socket; `deploy-runner-01` (label `homelab-deploy`) runs the gated deployments. No
workflow of this repository is started by a pull request.

## Workflows

<!-- map:workflows:start -->
| Workflow | Runs on | Runner | Repository variables that gate it | Jobs |
|---|---|---|---|---|
| [Deploy](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/.forgejo/workflows/deploy.yml) | workflow_dispatch | `homelab-deploy` | `DEPLOY_RUNNER_APPROVED` | deploy |
| [Documentation validation](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/.forgejo/workflows/harness-docs-validate.yml) | push to main, workflow_dispatch | `homelab-iac` | `CI_QUALITY_APPROVED` | check |
| [Wiki publication](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/.forgejo/workflows/harness-wiki-publish.yml) | push to main, workflow_dispatch | `homelab-iac` | `CI_QUALITY_APPROVED` | publish |
| [Publish CI base image](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/.forgejo/workflows/publish-ci-base.yml) | workflow_dispatch | `homelab-publish` |  | publish |
| [Publish Vulnerability-Lookup image](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/.forgejo/workflows/publish-vulnerability-lookup.yml) | workflow_dispatch | `homelab-publish` |  | publish |
| [Validate](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/.forgejo/workflows/validate.yml) | push to main, workflow_dispatch | `homelab-iac` | `CI_QUALITY_APPROVED` | validate |
<!-- map:workflows:end -->

## Checks

The verification commands of [`harness.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/harness.yaml): all offline, runnable on the workstation and in CI.

<!-- map:checks:start -->
| Check | What it proves |
|---|---|
| `whitespace` | No whitespace errors in the working tree (also enforced in CI) |
| `merge-gate` | The complete CI suite (every run step of validate.yml and harness-docs-validate.yml) on one commit in a clean checkout; scripts/lead-integrate.sh runs main's trusted copy as claude-gate before main moves |
| `harness-check` | Frontmatter, links, indexes and sensitive-data rules for docs/, milestones/, tasks/ |
| `quality` | Parses every tracked YAML/Python/shell file and guards the CI activation gate |
| `terraform-fmt` |  |
| `terraform-validate` | The legacy Terraform roots and the example, the list of validate.yml (tests/mgmt-control.py compares them; the OpenTofu roots have their own make *-check), backend disabled and a throwaway TF_DATA_DIR (never touches local state) |
| `mgmt-check` | OpenTofu root for mgmt-control-01 (fmt, validate, mocked tofu test) plus auth/Make guard tests; offline |
| `deploy-runner-check` | OpenTofu roots deploy-runner and ci-disposable (fmt, validate, mocked tofu test), playbook syntax, wrapper/role/workflow/Make guard tests; offline |
| `k3s-cluster-check` | OpenTofu root k3s (fmt, validate, mocked tofu test), configure-k3s syntax, host-key script, role/template/kubeconfig/Make guard tests; offline |
| `storage-check` | OpenTofu root storage (fmt, validate, mocked tofu test), playbook syntax, NFS role/StorageClass/Make guard tests; offline |
| `postgresql-check` | OpenTofu root postgresql (fmt, validate, mocked tofu test), playbook syntax, Patroni role/access/Make guard tests; offline |
| `ci-runner-check` | OpenTofu roots ci-runner and ci-runner-pool (fmt, validate, mocked tofu test; the pool root fetches its pinned doku-tofu-modules release), playbook syntax, rendered runner pool configuration, clean-up script, Homepage card and Make guard tests; offline |
| `validation-guest-check` | OpenTofu root validation-guest (fmt, validate, mocked tofu test; fetches its pinned doku-tofu-modules release), playbook syntax, rendered packet filter against the gate's network, sudo rule against lead-integrate.sh, integrations and Make guard tests; offline |
| `dns-check` | OpenTofu root dns (fmt, validate, mocked tofu test), playbook syntax, AdGuard Home role/configuration/Make guard tests; offline |
| `truenas-check` |  |
| `theme-check` | The NAS's apps as files, placeholders for secrets, gated apply; offline |
| `edge-check` | OpenTofu root edge (fmt, validate, mocked tofu test), playbook syntax, routes matching the DNS answers, certificate, firewall, shared address and Make guard tests; offline |
| `vaultwarden-check` | OpenTofu root vaultwarden (fmt, validate, mocked tofu test), playbook syntax, the service's unit, firewall, edge route and Make guard tests; offline |
| `media-check` | OpenTofu root media (fmt, validate, mocked tofu test), playbook syntax, Compose project, NAS protection, firewall, routes and Make guard tests; offline |
| `home-assistant-check` | Home Assistant OS root, pinned image, guest network script and Make guards; offline |
| `pve-media-check` | Shared installation media roots pve-media-storage and pve-media and module media-datastore (fmt, validate, mocked tofu test), plan policy, the definition's decisions, haos-image.sh refusals, media audit against fake API answers; offline |
| `phase-check` | OpenTofu root phase (fmt, validate, mocked tofu test), its playbook, the Compose project, the edge route and Make guards, and scripts/secrets.py with fake stores (workstation only; needs age) |
| `observability-check` | Renders the four pinned observability charts, checks allow-lists against dashboard and alert queries, routes and agent templates (workstation only; needs helm and the chart downloads) |
| `ingress-check` | Renders the pinned cert-manager chart and checks issuer, wildcard certificate, Traefik store and the routes carried over from the legacy Caddy (workstation only; needs helm and the chart download) |
| `argocd-check` | Renders the pinned Argo CD chart and checks route, project limits and every Application (workstation only; needs helm and the chart download) |
| `windmill-k3s-check` | Renders the pinned Windmill chart and checks route, database roles and the scripts of windmill/ (workstation only; needs helm and the chart download) |
| `homepage-k3s-check` | Renders the dashboard's manifests and checks route, sign-in, cards and the widget data API on canned data (workstation only; needs kubectl) |
| `wiki-check` | Renders the pinned Wiki.js chart and checks route, database, the documentation export, the configuration tool against an in-memory wiki, the retired Forgejo-wiki publication and the Wiki tab tool against a fake Forgejo (workstation only; needs helm and the chart download) |
| `authentik-check` | Renders the pinned Authentik chart and checks route, blueprints and the single sign-on wiring of every application (workstation only; needs helm and the chart download) |
| `netbox-check` | Renders the pinned NetBox chart and runs the inventory reconciliation against an in-memory NetBox (workstation only; needs helm and the chart download) |
| `headlamp-check` | Renders the pinned Headlamp chart and checks access rules (workstation only; needs helm and the chart download) |
| `ansible-syntax` |  |
| `compose-config` | Static Compose validation with synthetic inputs; starts nothing |
| `offline-tests` | Offline test scripts run by CI (mocked providers, synthetic fixtures; flux/homepage need kubectl) |
<!-- map:checks:end -->

## Documentation publication

A push to `main` that touches the documentation publishes it once: the page tree that Wiki.js pulls
([`scripts/wiki-export.py`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/scripts/wiki-export.py), <https://wiki.doku-lab.net>, [guide](/docs/guides/wiki)).
The Forgejo built-in wiki is no longer published (ADR-029); homelab-iac's Wiki tab links to the portal, the SDK
repositories have none for now ([`services/forgejo/external-wiki.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/forgejo/external-wiki.yaml)). The portal is generated:
edit the repository, never the wiki.
