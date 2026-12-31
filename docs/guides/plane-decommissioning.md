---
title: 'Plane decommissioning: what was removed, the recovery archive, how to restore'
description: 'TASK-126: Plane destroyed live on 2026-12-09; the age-encrypted final archive (where, checksum, contents), how to restore its database, what stays on purpose and the five live steps after the removal is merged'
published: true
tags:
- guide
- current
- plane
- decommissioning
- recovery
- openproject
editor: markdown
date: '2026-12-31T00:00:00.000Z'
dateCreated: '2026-12-08T00:00:00.000Z'
---

# Plane decommissioning: what was removed, the recovery archive, how to restore

> **ID:** GUIDE-plane-decommissioning · **Type:** guide · **Status:** current · **Updated:** 2026-12-31 · **Source:** Homelab/homelab-iac · commit [689c70b419e2](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/689c70b419e22ebc9766e1e6d59ba852e4b19c48/docs/guides/plane-decommissioning.md) · `docs/guides/plane-decommissioning.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/plane-decommissioning.md)
>
> **Related:** [TASK-126 — Plane retirement: card removed, then the full decommissioning and the SDK's archival after the verified cutover](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-126-plane-retirement-card-removed-then-the-full-decommissioning.md) · [TASK-097 — Cutover to OpenProject as the one operational backlog, lead scheduling through it, and the live acceptance scenario](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-097-cutover-to-openproject-as-the-one-operational-backlog-lead-s.md) · [TASK-071 — Object-storage consolidation: Plane's bundled MinIO and other S3 consumers move to Garage](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-071-object-storage-consolidation-plane-s-bundled-minio-and-other.md) · [ADR-030 — OpenProject owns the operational backlog after the cutover; Git keeps desired state, decisions and evidence](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g) · [ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [Plane Community Edition on k3s](/docs/guides/plane) · [OpenProject cutover runbook](/docs/guides/openproject-cutover-runbook)

The operator retired Plane on 2026-12-08 (TASK-126, its work package in OpenProject); OpenProject is the one backlog
since the cutover ([ADR-030](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g)).
This page is the record. How Plane ran: the archived [Plane guide](/docs/guides/plane).

## Destroyed live, 2026-12-09 01:28Z to 01:50Z (the lead)

After every Plane workload was scaled to zero and the archive below was taken and restore-tested:

- Argo CD application `plane`; namespace `plane` (49 objects, the Valkey and RabbitMQ volumes, the Secrets); the
  retained MinIO volume object and its directory `/srv/k3s/plane` on storage-01.
- On the shared PostgreSQL: `DROP DATABASE plane`, `DROP ROLE plane` (the cluster, the group `app` and the backups
  untouched).
- Garage: bucket `plane-uploads` (0 objects) and its three keys.
- Windmill: schedule `f/plane/reconcile_every_15min`, script `f/plane/reconcile`, variable `f/plane/api_key`.
- Workstation: the broker timer disabled, its two unit files removed.

The repository's side (deployment, integrations, engineering code, the worker interface, the migration tool) left in
the same integration as this page.

## The recovery archive

`.local/recovery/plane-archive-20261209T013037Z.tar.age` on the lead's workstation (22 MB), beside the recovery
bundle; encrypted with `age` to `keys/operator-recovery.age.pub`; SHA-256 beginning `16cd5850`. Kept with its checksum
like the bundle; never deleted without a new decision. Contents:

- `database/`: `pg_dump -Fc` of `plane`, restored into a disposable PostgreSQL before anything was destroyed, with
  equal counts (112 issues, 656 activities, 81 relations);
- `objects/`: the uploads bucket, 0 objects (the database counts 0 file assets);
- `export/`: the last Plane export; `sync/`: the synchronization state;
- `keys/plane.env`: Plane's two secret keys (the settings in the database are encrypted with them);
- `ARCHIVE.txt`, `SHA256SUMS`.

## Restoring the database

```sh
sha256sum plane-archive-20261209T013037Z.tar.age             # begins 16cd5850
age -d -i <the operator's recovery identity> plane-archive-20261209T013037Z.tar.age > plane-archive.tar
tar xf plane-archive.tar && cd plane-archive-*/ && sha256sum -c SHA256SUMS
createdb plane
pg_restore --no-owner -d plane database/*.dump
```

A running Plane needs v1.5.1 with chart plane-ce 1.9.2 from Git history and the keys of `keys/plane.env`.

## What stays on purpose

Git history; ADR-022, ADR-027 and ADR-030; the archived [Plane guide](/docs/guides/plane); `services/openproject/migration-decisions.yaml` and the migration
manifest's checksum (`services/openproject/migration-manifest.sha256`); the shared PostgreSQL's own backups, which age
out by their retention. The SDK `doku-automation/doku-plane-sdk`, its releases and its `doku-plane` package versions
(0.1.0 to 0.3.0) were kept until the operator authorized their deletion (#1099 comment 5133); they are deleted after
#1238. Restoring the archive needs none of them.

## After the merge (the lead's five live steps)

1. The DNS answer `plane.doku-lab.net`: `make dns-configure-plan`, then `make dns-configure`.
2. The relay directory `/srv/plane-relay`: `make agent-compute-configure` (the role removes it and the broker's unit
   files by literal path).
3. The store's Plane keys: every key of `/plane`, `PG_APP_PLANE_PASSWORD` in `/postgresql`, the two admin keys of
   `plane-uploads` in `/garage` (the two secret keys are in the archive).
4. The SDK repository `doku-automation/doku-plane-sdk` archived on Forgejo (README notice first); releases and package
   versions kept (deleted since, #1238).
5. The last series of the two retired jobs deleted in VictoriaMetrics (`homelab_job_*{job=~"plane-broker|plane-reconcile"}`),
   so the `automation` alerts do not fire for them during the week they would stay visible.

Left on purpose until later: the log redaction's drop stage for Plane's `process_logs` lines (removing it moves the
redaction fingerprint; it leaves with the next redaction change).
