---
id: GUIDE-wiki
title: "Wiki.js documentation portal: publication, navigation, provenance, failure detection and access"
summary: "How the DokuLab documentation reaches Wiki.js from Git: the export, the portal and domain pages, provenance, removed pages, the SDK repositories, the alerts, who can read it and what to back up."
type: guide
status: current
importance: 3
created: 2026-12-05
updated: 2026-12-05
tags: [guide, wiki, ci, monitoring]
topics: [wiki, forgejo, ci, observability, backup, sdk, security]
source_paths: [scripts/wiki-export.py, scripts/wiki-admin.py, .forgejo/workflows/harness-wiki-publish.yml, services/wiki/values.yaml, services/wiki/access.yaml, windmill/f/wiki/freshness.py, services/observability/alerts.yml, services/observability/cluster.alloy, tests/wiki.py]
related: [TASK-088, TASK-029, TASK-035, TASK-070, TASK-087, ADR-017, ADR-022, ARCH-dokulab-program, REF-wiki-js-3-5-git-storage-navigation-and-metrics, REF-wiki-js-3-4-requirements-container-settings-and-migration-fr]
---

# Wiki.js documentation portal

`https://wiki.doku-lab.net` (Wiki.js 3.5.0 on k3s, [`services/wiki`](../../services/wiki/values.yaml)) is the
human-readable portal of the DokuLab documentation. Git is the only source: every page is generated, the wiki never
writes to Git, and nothing is maintained in the wiki by hand. An editing workflow from the wiki would need its own
reviewed decision. Behaviour of the wiki itself: [Wiki.js 3.5 reference](../reference/external/wiki-js-3-5-git-storage-navigation-and-metrics.md).

## Publication

1. A push to `main` that touches what the export reads runs [`harness-wiki-publish.yml`](../../.forgejo/workflows/harness-wiki-publish.yml)
   (main only, `homelab-iac` runner, the job's own token, no other credential).
2. [`scripts/wiki-export.py`](../../scripts/wiki-export.py) builds the tree and pushes it to the branch `wiki` of
   homelab-iac as one commit on top of the previous export (never forced). Same commits, same tree.
3. The wiki's Git storage pulls that branch every five minutes (`syncMode: pull`, `scripts/wiki-admin.py`) and applies
   the diff since the commit it last pulled: new and changed files are imported, deleted ones deleted, renamed ones
   moved.

`make wiki-export WIKI_EXPORT_DIR=…` writes the same tree locally (`--no-repositories` in the script leaves the SDK
repositories out when offline). The Forgejo wiki (TASK-035) is a second generated view of the same files, not a
second source.

## What is published

- **homelab-iac**: `README.md` (as `repositories/homelab-iac`), `AGENTS.md`, `docs/` without the archive,
  `milestones/`, `tasks/`, `history/`. Only files Git tracks: an untracked file or anything under `.local/` is never
  read.
- **SDK repositories**: every repository of the [registry](../architecture/dokulab-program.md#registry) whose status
  says public and whose version cell names a release tag (`vX.Y.Z`): its tracked Markdown at that tag (README,
  CHANGELOG, module READMEs; not `tests/` or hidden folders), under `repositories/<name>/`. Read anonymously; each
  repository stays the owner of its documentation. A tag that cannot be read stops the export, because a repository
  left out would delete its pages at the next pull. To publish a new release, update the registry row: the change of
  `docs/` runs the export.
- **Generated pages**: the portal home (the wiki's home page), `domains` and `domains/<domain>`, one index per
  folder. `tasks` is labelled as the historical record: the work state of tasks belongs to Plane (ADR-022, TASK-087);
  the Git record (goal, scope, evidence) stays published, read-only like every page.
- `.wiki-export.json` at the branch root: the commit of each repository and the number of pages. The wiki ignores
  files whose name starts with a dot.

## Navigation

The home page lists the domains that have documents, the entry documents, the maps of `docs/hubs` and the
repositories with their published revision. A document belongs to each domain one of whose terms is among its
`tags` or `topics`, or matches its `type` (`DOMAINS` in the export). A domain no document names has no page. The maps
are listed under their subject, not as procedures. To file a document in a domain, give it a matching tag or topic;
do not edit a list. `tests/wiki.py` fails for a domain entry that leads nowhere, a domain page that differs from the
front matter, a document of `docs/` in no domain (indexes and home excepted) and any internal link without a page.

The sidebar is the wiki's own: menus are database rows, not files. On a site created on 3.x the navigation
automations are on, `includeStorageOperations` included. Each imported top-level page (`domains`, `docs`, `tasks`,
…) is then added to the site-wide menu, and each folder (`domains/`, `docs/decisions/`, …) gets a menu of its pages.
So the domains reach the sidebar from the exported tree, with no call to `wiki-admin.py`. If Administration →
Navigation → Automations shows them off on the live site, either turn on "include storage operations" there, or add a
`Domains` link (`/domains`) to the site-wide menu. Both are one-time settings in the wiki's database; neither writes
Git.

## Provenance

Every page of a repository document starts with its ID, type, status and date, then **Source:** repository, the
commit that last gave the file its content (an immutable `src/commit/<sha>/<path>` link), the path, and the file on
its branch or tag. The front matter's relations (`related`, `related_decisions`, `related_tasks`,
`related_milestones`, `depends_on`, `superseded_by`) are links under it. The home page names the commit of the
export.

## Removed and renamed pages

A file that disappears from the branch is deleted from the wiki at the next pull. A rename that git recognises moves
the page and keeps its history; otherwise the old page is deleted and the new one created. This only holds while the
branch keeps its history. A force push, or a wiki pointed at another branch, makes the next pull take the branch
as it stands and apply nothing; the import that follows never deletes, so orphans would remain. The export never
forces.

Live check (the lead): after the first export of TASK-088 is pulled, `make wiki-status` must report the same number
of pages as the export. The old home page `README.md` becomes the portal; the repository README moves to
`repositories/homelab-iac`. Then delete or rename a document on `main` and check that its old path answers "page not
found" after the next pull.

## Failure detection

| Failure | Signal | Alert |
|---------|--------|-------|
| Export failed or did not run | `windmill/f/wiki/freshness` (every 15 minutes, read-only, anonymous) runs `wiki-export.py --freshness`: the commit in `.wiki-export.json` against main's newest commit touching the export's paths. Pushes `homelab_job_*{job="wiki-publication"}`; the last success stays at the first commit not exported | `AutomationJobStale` (behind for 30 minutes), `AutomationJobFailing` (the check failed 3 runs in a row) |
| Wiki's pull stale or failing | The wiki's own `/metrics` (turned on by `make wiki-configure`, anonymous from private addresses, scraped by Alloy in the cluster): `wiki_pages_total` against `homelab_wiki_export_pages` | `WikiPagesNotPulled` (different for 30 minutes) |
| Wiki scheduler stopped (no pull at all) | `wiki_scheduler_healthy` | `WikiSchedulerStopped` |
| Wiki down | blackbox probe `wiki` | `ServiceNotAnswering` (existing) |

No credential is added anywhere: the repository is public, VictoriaMetrics' import API and the wiki's metrics
endpoint take anonymous requests from the cluster. A page edited by hand in the wiki is overwritten by the next change
of its file. A page created by hand makes `WikiPagesNotPulled` fire. Both are intended.

## Read access and sensitive content

- **Who can read**: only from the administration LAN and the cluster (`services/wiki/access.yaml`). Only signed-in
  users: Wiki.js 3.5 seeds the Guests group with a rule that denies reading, and `wiki-admin.py` never changes groups.
  Sign-in is the local administrator or Authentik, which lets only `homelab-admins` in and enrols them as wiki
  administrators. So today the readers are the platform's administrators. Not verified live; check from a private
  browser window that the home page asks for a sign-in.
- **What would be exposed if guests could read**: the export holds nothing that is not already in the public
  homelab-iac repository and its GitHub mirror. It does gather in one place the addresses and guest layout
  (infrastructure inventory, network map, investigations), operating procedures, the decision and task records, and
  the agents' instructions. Opening the portal beyond the LAN, or to guests, is an operator decision. Nothing in this
  task changes it.
- **Rule**: only tracked files are exported; a document whose front matter says `visibility: private` is left out;
  a page that looks like it holds a private key, an authorization header, an access token, an AWS key or an age
  secret key stops the export. The file is named, the value never printed. Secrets live only in Phase and `.local/`
  (AGENTS.md), which the export never reads. `tests/wiki.py` (`sensitive_and_private`) covers all of it.

## Backup and recovery

Requirement for [TASK-070](../../tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md): the wiki
database `wiki` on the shared PostgreSQL holds settings, accounts, sign-in methods, menus, the Git storage's agreed
commit and page history. It is covered by the PostgreSQL backup; no separate dump is needed. Configuration:
`services/wiki` and `scripts/wiki-admin.py` in Git, the Secret `wiki-secrets` re-created from Phase `/wiki` and
`/postgresql` by `make wiki-deploy`. Uploaded assets: none. The Git target carries pages only, the deployment has no
volume, and `wiki_assets_total` reports any asset uploaded by hand; such an asset would be in the database and the
PostgreSQL backup.

The wiki is not needed to recover anything: every page is generated from Git and readable there, and the wiki runs
on k3s with nothing outside it depending on it. A wiki lost with its database is rebuilt by `make wiki-deploy`, then
`make wiki-configure` (configure, sync, import of the whole branch).

## Live steps after a change of this chain

```
# 1. the wiki's metrics endpoint (configure changes only what differs)
scripts/secrets.py run /wiki /authentik -- make wiki-configure WIKI_CONFIGURE_APPROVED=yes
# 2. the scrape (services/observability/cluster.alloy) reaches the cluster through Argo CD's `monitoring` application;
#    the rules (alerts.yml) through the observability VM:
scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes
# 3. the freshness check: make windmill-push, one manual run of f/wiki/freshness ("current": true), then
#    enabled: true in windmill/f/wiki/freshness_every_15min.schedule.yaml and make windmill-push again
scripts/secrets.py run /windmill -- make windmill-push
# 4. the wiki holds what the export published
scripts/secrets.py run /wiki -- make wiki-status
```
