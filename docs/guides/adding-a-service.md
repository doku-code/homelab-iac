---
title: Adding a service
description: Where a new service's deployment goes, and the service integration contract as the checklist its change and its task must meet
published: true
tags:
- guide
- current
- service
- homepage
editor: markdown
date: '2026-12-22T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# Adding a service

> **ID:** GUIDE-adding-a-service · **Type:** guide · **Status:** current · **Updated:** 2026-12-22 · **Source:** Homelab/homelab-iac · commit [f24be6e2cf4b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f24be6e2cf4b26404f5c99908da604cd0ce80c69/docs/guides/adding-a-service.md) · `docs/guides/adding-a-service.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/adding-a-service.md)
>
> **Related:** [TASK-062 — Service integration contract: Homepage, catalog and platform integration for every deployed service](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-062-service-integration-contract-homepage-catalog-and-platform-i.md) · [TASK-104 — Automated accessibility verification: synthetic checks of every user-facing URL (DNS, TLS, expected response or login redirect) with alerts and an overview](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-104-automated-accessibility-verification-synthetic-checks-of-eve.md) · [ADR-023: data services — PostgreSQL first, Garage for S3, central caches and brokers, explicit exceptions](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage) · [Data services: inventory and consolidation](/docs/architecture/data-services) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap)

A service is deployed when it runs; it is **operationally complete** when it has every integration below that
applies to it. The rule is the *service integration contract* of [`AGENTS.md`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/AGENTS.md); this guide is its
checklist. The integrations land in the change that deploys the service. Only an integration that no test checks
may stay an open item of the service's task, with an owner; the Homepage card never does
(`tests/service-integration.py` fails without it), and authentication follows ADR-017 as `AGENTS.md` states it.

## Where the deployment goes

Guests come from the shared modules and generic roles from `doku.infra`: [shared building blocks](/docs/guides/shared-building-blocks).

- In k3s (ADR-011): `services/<service>/` (manifests or Helm values with a `kustomization.yaml`) and an Argo CD
  Application in `services/argocd/apps/`; a Make target only if it needs a Secret from the secret store.
- Outside k3s (ADR-020): what must survive a cluster outage gets its own guest (OpenTofu root + Ansible role) and
  its name on the edge proxy pair (`ansible/vars/edge.yml`).
- Flow and layer owners: [platform architecture](/docs/architecture/platform) ("Key flows").

## Checklist (copy into the service's task as acceptance criteria)

- [ ] **Homepage card** in `services/homepage/config/services.yaml`: name, icon (the dashboard-icons name, as
      the other cards), short description in the existing tone, group, working URL, and `id`.
- [ ] **Health indicator**: the card's id in `HEALTH_CARDS` (`config/custom.js`) and a check in
      `metrics/sources.json` (an HTTP check; `"kind": "cronjob"` for a CronJob, with `max_age_hours` the
      schedule's interval plus the Job's deadline, so one missed run shows as late), or a widget of its own.
- [ ] **DNS, TLS and route**: the name in `ansible/vars/dns.yml`; a Traefik route in k3s with the wildcard
      certificate, or an entry in `ansible/vars/edge.yml` for a backend outside k3s (`tests/edge.py`).
- [ ] **Accessibility evidence** (TASK-104): each name's `access` in its line of `ansible/vars/dns.yml`: `page`
      (its own page or login page), `sign-in` (forward authentication: someone not signed in ends on Authentik's
      sign-in page) or `refusal` (a machine endpoint), plus the `machine:` paths machines use (APIs, registry,
      health), which never redirect to a sign-in. Run `scripts/access-probes.py` and `scripts/grafana-dashboards.py`;
      `tests/access.py` fails for a routed name without a declaration and for a declaration that the catalog, the
      card, the route or Authentik's lists contradict. After deployment the evidence is the name's rows on the
      *Accessibility* dashboard as declared (not a healthy pod), recorded in the task with the time it was read.
- [ ] **Authentication** as ADR-017: Authentik blueprint, its name in `AUTHENTIK_CLIENTS` (or
      `AUTHENTIK_FORWARD_AUTH`) and its entry in `tests/authentik.py`; local administrator kept.
- [ ] **Credentials** in the secret store (Phase, `scripts/secrets.py`), written to the cluster by an approved
      Make target; none in Git.
- [ ] **Data services** ([ADR-023](/docs/decisions/adr-023-data-services-postgresql-first-on-the-shared-cluster-garage)):
      name what the service uses — a database and role on the shared PostgreSQL (`ansible/vars/postgresql-apps.yml`,
      password in Phase `/postgresql`), a bucket and key on Garage, a central cache or broker — and switch off the
      chart's or Compose file's bundled ones. A bundled server it cannot do without is an entry in
      `services/data-services-exceptions.yaml` (reason and task), and its row in the
      [data-service inventory](/docs/architecture/data-services). `tests/data-services.py` fails otherwise; a new
      chart adds its data-service toggles to `CHART_TOGGLES` (or an empty list).
- [ ] **NetBox**: the guest or the service registered (ADR-016, `make netbox-plan`). A new OpenTofu root goes under
      `iac_roots` in `services/netbox/inventory.yaml` with `unapplied: true` while it has never been applied: the
      sync skips a marked root (one line on stderr) instead of stopping at its missing state, and refuses the mark
      once a `terraform.tfstate` exists. Remove the mark in the change that follows the first apply. An unmarked
      root without a state stops every sync, on purpose: a state missing on the wrong machine must not read as "no
      machines".
- [ ] **Where the data lives** ([placement policy](/docs/architecture/data-services#placement-policy)): active
      data on SSD or NVMe (`app-pool`, `fast-pool`, the k3s and Proxmox NVMe volumes), bulk data on `tank`, and **no
      runtime dependency on `backup-pool`**: only a backup or recovery job may mount it (`soft`), and only once it is
      listed in `tests/backup-coverage.py` (`BACKUP_WORKLOADS`).
- [ ] **Monitoring and alerting**: metrics or a probe, and an alert where an outage matters.
- [ ] **Backup and recovery**: what holds state, where its backup goes, how it is restored; or "stateless". Its row in
  the [coverage matrix](/docs/architecture/backup-and-recovery#coverage-matrix) (`tests/backup-coverage.py` fails for
  an Argo CD application without one); a database on `doku-pg` is covered by the cluster's backups. The destination
  follows the [storage policy](/docs/architecture/backup-and-recovery#storage-policy): a durable copy on TrueNAS's
  `backup-pool` (a dataset of its own under `backup-pool/backups/`, with a quota), never only on `fast-pool`, never on a
  Proxmox compute node or a volume served from one (`nvme-shared`); the job itself may run anywhere. A Garage bucket's
  objects follow Penpot's assets copy (`services/penpot/assets-backup.yaml`, [guide](/docs/guides/penpot#backup-and-recovery)).
- [ ] **Documentation**: a guide in `docs/guides/` and the architecture or catalog entry
      ([program](/docs/architecture/dokulab-program), [platform](/docs/architecture/platform)).
- [ ] **Dependency maintenance**: its pins reachable by Renovate (`services/renovate/README.md`).

**Headless services** (no interface of their own, such as a CronJob) still get an operational card: it links to
something that exists (the bot's Forgejo page, the guide) and its status line reflects the workload (the last run
of the CronJob). Never an invented dashboard. An internal engineering mechanism (the CI runners, the validation guest,
the access probes) gets no card without the operator's approval: `NO_CARD` in the test lists them (2026-12-09).

## The test

`.venv/bin/python tests/service-integration.py` (offline; CI runs it) collects every routed name (the `Host(...)`
rules under `services/`, the hosts of chart-rendered routes in its `CHART_ROUTES`, the edge routes) and fails for a
name without a Homepage card, unless its `EXEMPT` table gives a one-line reason. It also fails when DNS sends a
name to the cluster that no collected route serves, when a card has no `id` or no status line, when a directory
under `services/` holds a CronJob and no route but is not in `HEADLESS`, and when a service listed in `HEADLESS`
has no card, and when a card exists for a mechanism of `NO_CARD`. A new chart whose route comes from its values adds its host to `CHART_ROUTES`; a new headless service
adds itself to `HEADLESS`.

`.venv/bin/python tests/data-services.py` (offline; CI runs it) checks the data-service step: see the
[inventory](/docs/architecture/data-services#how-the-check-works).

The other integrations (authentication, secrets, NetBox, monitoring, backup, documentation, Renovate) are checked
by their own tests where they exist (`tests/authentik.py`, `tests/edge.py`, …) and otherwise by review against
this checklist.
