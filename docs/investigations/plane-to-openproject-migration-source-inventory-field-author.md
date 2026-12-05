---
title: 'Plane to OpenProject: migration source inventory, field authority and manifest (2026-12-05)'
description: What Plane and the Git task records hold, which is authoritative per field, what the destination must reproduce, and the verified pre-migration backup
published: true
tags:
- investigation
- current
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# Plane to OpenProject: migration source inventory, field authority and manifest (2026-12-05)

> **ID:** INV-plane-to-openproject-migration-source-inventory-field-author · **Type:** investigation · **Status:** current · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [8395c08f3f3c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/8395c08f3f3c079061c1e1ea4979beb95c883dd7/docs/investigations/plane-to-openproject-migration-source-inventory-field-author.md) · `docs/investigations/plane-to-openproject-migration-source-inventory-field-author.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/plane-to-openproject-migration-source-inventory-field-author.md)

## Question

What do the Plane installation and the Git task records hold on the day the operator decided to replace Plane with
OpenProject (M025, ADR-027), which of the two is the authority for each field, what must the destination reproduce,
and is there a recoverable backup of Plane before anything is migrated?

## Method

Read-only, by the lead, on 2026-12-05: `make plane-sync-plan` and `make plane-export` (Plane's API with the
synchronization's token), row counts in Plane's database on the shared PostgreSQL through the administrator path of
`postgresql-status` (counts only, nothing written), a listing of the bundled object store's bucket, the Git task and
milestone records at main `2918df187`. Raw artifacts stay under `.local/` (export, dump); nothing sensitive is here.

## Findings

### Source counts

| Object | Git | Plane (API export) | Plane (database) | To reproduce in OpenProject |
|---|---|---|---|---|
| Task records / work items | 91 task records (64 with a `program` block, 27 older) | 64 active items: 62 in Program Management, 2 in the homelab-iac project, 0 in the six other repository projects | 76 rows: 64 live in our eight projects, 7 soft-deleted (all in Program Management), 5 in a ninth project | 91 work packages (every task record, including the 27 that were never in Plane) |
| Projects | 8 in `services/plane/projects.yaml` | 8 | 9: ours plus `SYNCTEST` "Sync test" | The Program Management project and one subproject per participating repository with work (TASK-094) |
| Milestones | 25 records (M000 to M025) before this change | 25 modules (as last synchronized) | 28 module rows | One version per milestone, shared from the parent project |
| Dependencies | `depends_on` of the records | 53 blocked-by pairs | | 53 relations, with `depends_on` as the source and the export as the cross-check |
| Comments | none | 1 (on item HOMEL-68 of Program Management) | 1 | 1, imported as a quoted note naming its author and time |
| Attachments | none | 0 | 0 file assets; the bundled object store's bucket `uploads` holds 0 objects | 0 |
| Assignees, parents | `program.agent` text | none set | | Assignee from the service identities (TASK-096), no parent links to carry |
| Pages, views, cycles | views declared in `services/plane/views.yaml` | | 2 pages, 1 view, 2 cycles | Not migrated: saved queries and boards are rebuilt from `services/openproject/structure.yaml` (TASK-094); the two pages and two cycles are the synchronization's own demonstration objects |
| People | | | 3 users (the operator, the synchronization's bot, the instance administrator) | Separate identities per role (TASK-096); nobody is impersonated |

Every live Plane item of our eight projects carries the external identifier of a Git task record; no item exists only
in Plane. `make plane-sync-plan` reported ownership `git`, 0 drift, 0 conflicts.

### Authority per field

| Field | Authority today | Note |
|---|---|---|
| Identifier (`TASK-NNN`, `Mnnn`), title, summary, objective, context, acceptance criteria, verification, evidence | Git task record | Plane's description is rendered from it |
| Status and stage | Git (`status`, `program.stage`) | Plane's state is the mirror; a difference at migration time is a conflict line, not resolved silently |
| Priority, milestone, dependencies, workstream, repository | Git | |
| Assignment (which session works on it) | Git (`program.agent`, `program.workspace`) | |
| Comments | Plane | one comment exists |
| Attachments | Plane | none exist |
| Decisions, guides, architecture | Git, published to Wiki.js | unchanged by the migration |

So the migration's source is Git for everything except the one comment, and the Plane export is the cross-check.

### Excluded from migration

- `SYNCTEST` "Sync test" and its 5 items: synthetic content from the development of the synchronization.
- The 7 soft-deleted items of Program Management: superseded duplicates from early synchronization runs.
- Plane's 2 pages, 2 cycles and 1 view.

### Backup of Plane before migration

- Logical dump of Plane's database (`pg_dump -Fc --no-owner`) taken on the cluster's leader on 2026-12-05 19:13Z:
  `.local/plane-backup/plane-20261205T191338Z.dump`, 2 787 281 bytes, SHA-256 beginning `233422ee`.
- Restore verified: `pg_restore` into a disposable `postgres:18` container without network, exit 0, 110 tables, and
  the same counts as the source for issues, soft-deleted issues, comments, projects, pages, views, cycles, modules,
  file assets and users. The container was removed.
- Object store: the bucket is empty, so there is nothing to copy; the listing is the evidence.
- Configuration: `services/plane/` at the commit above (chart pin and values in Git). Secrets: store path `/plane`
  (the application keys `PLANE_SECRET_KEY` and `PLANE_LIVE_SERVER_SECRET_KEY` are needed to read stored secrets after
  a restore, plus the database, broker and object-store credentials), applied as the Kubernetes Secrets
  `plane-app-keys`, `plane-app-env`, `plane-live-env`, `plane-doc-store`, `plane-rabbitmq`.
- API export: `.local/plane-export/plane-export-20261205T185436Z.json` (and `.md`).

## Inferences

- The dump and the export exist only on the workstation today. A copy outside it follows when PostgreSQL's backups to
  Garage are live (TASK-070) or with the operator's external copies; until then a loss of the workstation and of the
  shared cluster together would lose Plane's one comment and its history of state changes, nothing else: the task
  records are in Git.
- `/plane` is not among the bootstrap paths of the recovery bundle; a restore of Plane after a loss of the secret
  store would need its two application keys. Adding the path to the bundle is proposed with TASK-098's retirement plan.

## Open questions

- The machine-readable manifest (identifiers, expected destination objects, unsupported mappings with their fallback)
  is written by `scripts/openproject-migrate.py plan` (TASK-095) and compared by its `verify`; this document is its
  human-readable source.
- Whether the 27 older task records get the same project mapping as the program tasks is decided in
  `services/openproject/structure.yaml` (TASK-094).
