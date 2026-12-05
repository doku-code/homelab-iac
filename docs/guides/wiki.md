---
title: Wiki.js documentation portal
description: 'How the DokuLab documentation reaches Wiki.js from Git: the export, the portal and domain pages, provenance, removed pages, the SDK repositories, the alerts, who can read it and what to back up.'
published: true
tags:
- guide
- current
- wiki
- ci
- monitoring
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# Wiki.js documentation portal

> **ID:** GUIDE-wiki · **Type:** guide · **Status:** current · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [0f2811541ba9](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/0f2811541ba90fe866fc968d6aa3e343b5736ded/docs/guides/wiki.md) · `docs/guides/wiki.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/wiki.md)
>
> **Related:** [TASK-088 — Wiki.js as the DokuLab documentation portal: domain navigation, provenance, several repositories, publication checks](/tasks/task-088-wiki-js-as-the-dokulab-documentation-portal-domain-navigatio) · [TASK-029 — Wiki.js 3 on k3s showing this repository's documentation](/tasks/task-029-wiki-js-3-on-k3s-showing-this-repository-s-documentation) · [TASK-035 — Documentation maps: hub pages generated from the repository and a wiki with a curated sidebar](/tasks/task-035-documentation-maps-hub-pages-generated-from-the-repository-a) · [TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](/tasks/task-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha) · [TASK-087 — Self-contained Plane work items and the documentation ownership model (Plane, Git and Forgejo, Wiki.js)](/tasks/task-087-self-contained-plane-work-items-and-the-documentation-owners) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [DokuLab engineering program](/docs/architecture/dokulab-program) · [Wiki.js 3.5: Git storage pull, navigation menus, guest access and the metrics endpoint](/docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics) · [Wiki.js 3.4: requirements, container settings and migration from 2.x](/docs/reference/external/wiki-js-3-4-requirements-container-settings-and-migration-fr)

`https://wiki.doku-lab.net` (Wiki.js 3.5.0 on k3s, [`services/wiki`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/wiki/values.yaml)) is the
human-readable portal of the DokuLab documentation. Git is the only source: every page is generated, the wiki never
writes to Git, and nothing is maintained in the wiki by hand. An editing workflow from the wiki would need its own
reviewed decision. Behaviour of the wiki itself: [Wiki.js 3.5 reference](/docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics).

## Publication

1. A push to `main` that touches what the export reads runs [`harness-wiki-publish.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/.forgejo/workflows/harness-wiki-publish.yml)
   (main only, `homelab-iac` runner, the job's own token, no other credential).
2. [`scripts/wiki-export.py`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/scripts/wiki-export.py) builds the tree and pushes it to the branch `wiki` of
   homelab-iac as one commit on top of the previous export (never forced). Same commits, same tree. The job's token
   is taken out of the process's environment at start and handed to the one `git push` only. An export never
   replaces a newer one: when the branch holds the export of a commit the job's commit does not contain (two runs
   overlapping, or an old job run again), it pushes nothing, exits 0 and prints both commits; a push refused because
   another export landed meanwhile is checked again once, never forced. Only a commit in the history of the remote's
   `main` is published: any other is refused, naming both commits, because recorded in the manifest it would make
   every later export skip. So `make wiki-publish` is never run from a commit that is not on `main`.
3. The wiki's Git storage pulls that branch every five minutes (`syncMode: pull`, `scripts/wiki-admin.py`) and applies
   the diff since the commit it last pulled: new and changed files are imported, deleted ones deleted, renamed ones
   moved.

`make wiki-export WIKI_EXPORT_DIR=…` writes the same tree locally (`--no-repositories` in the script leaves the SDK
repositories out when offline). Validation CI (`validate.yml`) runs `tests/wiki.py` and an export with
`--no-repositories` on every candidate, so a document that trips the checks fails before it merges, not when the
publication runs on `main`. The Forgejo wiki (TASK-035) is a second generated view of the same files, not a
second source.

## What is published

- **homelab-iac**: `README.md` (as `repositories/homelab-iac`), `AGENTS.md`, `docs/` without the archive,
  `milestones/`, `tasks/`, `history/`. Only files Git tracks: an untracked file or anything under `.local/` is never
  read. Only regular files: a symbolic link (mode 120000, or a link on disk), a submodule, a path through a link or
  out of the repository, a document over 1 MB or not UTF-8 is left out and named in the job's log. This holds for
  the SDK repositories too, whose content the export does not review.
- **SDK repositories**: every repository of the [registry](/docs/architecture/dokulab-program#registry) whose status
  column has `public` as one of its comma-separated parts and whose version cell names a release tag and its commit
  (`vX.Y.Z (commit <40-character hash>)`): its tracked Markdown at that tag (README, CHANGELOG, module READMEs; not `tests/` or
  hidden folders), under `repositories/<name>/`. Read anonymously; each repository stays the owner of its
  documentation. A row that is not public or names no tag is skipped and named in the output. A public row with a
  tag but no full commit, a tag that no longer points at the pinned commit, a clone that fails or takes over two minutes (its helper processes stopped with it),
  or a checkout over 200 MB stops the export, naming the repository: a repository left out would delete its pages at
  the next pull. To publish a new release, update the registry row with the tag and its full 40-character commit
  (`git ls-remote <repository> refs/tags/vX.Y.Z^{}`, or the tag itself for a lightweight tag): the change of `docs/`
  runs the export.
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
| Export failed or did not run | `windmill/f/wiki/freshness` (every 15 minutes, read-only, anonymous) runs `wiki-export.py --freshness`: the commit in `.wiki-export.json` against the commits on main's first-parent line that touch the export's paths. Pushes `homelab_job_*{job="wiki-publication"}`; while behind, the last success is the time the check first saw the oldest pending commit (kept in the script state; without a state, that commit's time on the first-parent line), so a commit written hours before its merge does not fire the alert | `AutomationJobStale` (behind for 30 minutes), `AutomationJobFailing` (the check failed 3 runs in a row) |
| Wiki's pull stale or failing | The wiki's own `/metrics` (turned on by `make wiki-configure`, anonymous from private addresses, scraped by Alloy from the Service; the route does not serve `/metrics`): `wiki_pages_total` against `homelab_wiki_export_pages` | `WikiPagesNotPulled` (different for an hour) |
| Metrics endpoint off or refused (the rule above would be blind) | `up{job="wiki"}` | `WikiMetricsMissing` (0 or absent for 30 minutes) |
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
- **Rule**: only tracked regular files are exported; a document whose front matter says `visibility: private` is
  left out. Secrets live only in Phase and `.local/` (AGENTS.md), which the export never reads. The real control
  against a committed credential is gitleaks in validation CI. The export's own patterns are a second net only: a
  private key, an authorization header with a value, GitHub/GitLab tokens, an AWS key (AWS's documented `…EXAMPLE`
  keys allowed), an age secret key, a NetBox `nbt_` token, a Phase `pss_service:`/`pss_user:` token, and a 40-character
  hexadecimal value assigned to `token`, `password`, `secret` or `api_key` (Forgejo and Authentik tokens). A match
  stops the export, naming the file, never the value. `tests/wiki.py` (`sensitive_and_private`) covers all of it.
- **Raw HTML**: Markdown from an SDK README can hold raw HTML, which Wiki.js renders. Its sanitization setting is the
  control (live step 7).

## Backup and recovery

Requirement for [TASK-070](/tasks/task-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha): the wiki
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

In this order: the alert rules only after the metrics endpoint is on (otherwise `WikiMetricsMissing` fires after 30
minutes), and the freshness schedule right after an export (otherwise the first runs report a branch behind).

```
# 1. the wiki's metrics endpoint (configure changes only what differs)
scripts/secrets.py run /wiki /authentik -- make wiki-configure WIKI_CONFIGURE_APPROVED=yes
# 2. the scrape (services/observability/cluster.alloy) reaches the cluster through Argo CD's `monitoring` application;
#    the rules (alerts.yml) through the observability VM:
scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes
# 3. the freshness check: make windmill-push, one manual run of f/wiki/freshness, then
#    enabled: true in windmill/f/wiki/freshness_every_15min.schedule.yaml and make windmill-push again
scripts/secrets.py run /windmill -- make windmill-push
# 4. the wiki holds what the export published
scripts/secrets.py run /wiki -- make wiki-status
```

5. Before the schedule is enabled, the manual run of `f/wiki/freshness` must print `"current": true` (after an
   export). Wait a minute after `make windmill-push` before that run: Windmill resolves a new version's requirements
   in a job of its own, and a run started before it ends still executes the previous version (seen on 2026-12-05:
   the traceback's line numbers were the old file's). A `# requirements:` header replaces what Windmill infers from
   the imports, so the header lists Windmill's own client too (`wmill`, at the server's version; `tests/wiki.py`). That run is also the only proof that the Windmill worker image has `git` (unverified) and that the
   exporter finds its `pyyaml` through `PYTHONPATH`; with the schedule on and either missing, `AutomationJobFailing`
   fires.
6. From the LAN, none of these answers metrics (expect 404, never a `wiki_` line), while `up{job="wiki"}` in
   VictoriaMetrics is 1:
   `for p in /metrics /metrics/ //metrics /Metrics; do curl -s https://wiki.doku-lab.net$p | grep -c '^wiki_'; done`
   (each prints 0). The route excludes them with ``!PathRegexp(`(?i)^/+metrics/?$`)``: Traefik v3 rule syntax, Go
   regexp, `(?i)` for any case, anchored by `^`/`$` [verified: Traefik reference "Rules and priority", v3 docs]. That
   the k3s release here (`v1.35.8+k3s1`) bundles Traefik v3 is [unverified]: the probes are the check.
7. Administration → Security (or the site's editor settings): HTML sanitization is on, so raw HTML from an SDK
   README cannot run script in a reader's session. Record the setting in the task.
8. Forgejo: the release tags of the published repositories are protected (Settings → Tags), so a tag cannot be
   moved by a push. The pinned commit in the registry stops an export from a moved tag either way.
