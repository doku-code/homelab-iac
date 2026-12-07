---
title: 'Wiki.js 3.5: Git storage pull, navigation menus, guest access and the metrics endpoint'
description: 'Wiki.js 3.5.0 from its source: a pull applies the diff since the last agreed commit (deletes, moves), dotfiles ignored, menus in the database, guests denied, metrics endpoint.'
published: true
tags:
- library-reference
- current
- reference
- external
- wiki
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# Wiki.js 3.5: Git storage pull, navigation menus, guest access and the metrics endpoint

> **ID:** REF-wiki-js-3-5-git-storage-navigation-and-metrics · **Type:** library-reference · **Status:** current · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [bbd11fd8a985](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/bbd11fd8a985b26df3cb8dcdfa0b9abd3a2796cf/docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics.md) · `docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics.md)
>
> **Related:** [Wiki.js 3.4: requirements, container settings and migration from 2.x](/docs/reference/external/wiki-js-3-4-requirements-container-settings-and-migration-fr) · [Wiki.js documentation portal](/docs/guides/wiki) · [TASK-088 — Wiki.js as the DokuLab documentation portal: domain navigation, provenance, several repositories, publication checks](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-088-wiki-js-as-the-dokulab-documentation-portal-domain-navigatio.md) · [TASK-029 — Wiki.js 3 on k3s showing this repository's documentation](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-029-wiki-js-3-on-k3s-showing-this-repository-s-documentation.md)

## Purpose

What the deployed wiki (3.5.0, `services/wiki`) does with the branch `wiki` that `scripts/wiki-export.py` pushes, where
its sidebar comes from, who may read it, and what it can tell monitoring. Read on 2026-12-05 from the source of the
tag `3.5.0` (files named in `source`); nothing here was run against the live wiki. The setup facts (API, sign-in,
first import) are in [the 3.4 reference](/docs/reference/external/wiki-js-3-4-requirements-container-settings-and-migration-fr).

## Usage in this project

The export pushes one commit on top of the previous one (never forced), the wiki pulls every five minutes in
`syncMode: pull`; [the portal guide](/docs/guides/wiki) describes the whole chain.

## Key APIs

| Topic | Notes |
|-------|-------|
| What a pull applies | The diff `git diff --name-status -M -z <last agreed commit> <remote head>`, applied once; the agreed commit is stored in the database per target, remote and branch [verified: storage.ts `changedPaths`, `publish`, `syncedCommit`] |
| Deleted file | Status `D`: the page (or asset) is deleted from the wiki ("a commit that deleted a file deletes the page or the asset here too") [verified: storage.ts `applyIncoming`, `removeFromWiki`] |
| Renamed file | Status `R`: the old path is removed and the new one imported, "which is what moves a page rather than losing its history". A rename git does not recognise (under 50 % similar) arrives as `D` plus `A`: old page deleted, new page created [verified: storage.ts; the second case observed in `tests/wiki.py`] |
| Root README | With `mapReadmeToHome`, a root `README.md` is the home page; its deletion deletes the home page [verified: storage.ts `removeFromWiki`] |
| Ignored paths | Any path segment starting with a dot, or ending in `.tmp`, is never imported, diffed or deleted [verified: storageFiles.ts `isIgnoredPath`]. `.wiki-export.json` relies on it |
| First sync, rewritten history | With no agreed commit (new target, other URL or branch, or a remote whose history no longer has that commit, e.g. after a force push) the remote is "taken up as it stands" and nothing is applied; `importAll` then imports every file but **never deletes**: pages of files removed meanwhile stay [verified: storage.ts `publish` (attaching), `importAll`] |
| Pull-only queue | In `pull` mode the wiki records none of its own edits; a page edited in the wiki is overwritten by the next change of that file [verified: storage.ts `acceptsWrites`, `publish`] |
| Navigation storage | Menus are database rows: one site-wide menu per locale (inherited by every page) and one per tree entry that overrides it; items are `link`, `header`, `separator` or `menu` (opens another menu). Set by `PUT /_api/sites/{site}/navigation/{navId}` (items) or `PUT /_api/sites/{site}/navigation/pages/{pageId}` (mode `inherit`/`override`/`overrideExact`/`hide`/`hideExact`, optional items) [verified: api/navigation.ts, models/navigation.ts] |
| Navigation automations | Site settings `navigation.*`: `addPagesToParentMenu` (alphabetical), `removePagesFromParentMenu`, `createFolderMenus`, `deleteOrphanedMenus`, `migrateLinksOnMove`, `updateLabelsOnRename`, and `includeStorageOperations` (also act on what an import or a Git sync does). A site created on 3.x has all of them on; a site that predates them has them off [verified: models/sites.ts defaults, migration `20261014075447_navigation-automation-settings`] |
| Guests | A new install seeds the Guests group with one rule that **denies** `read:pages`, `read:assets`, `read:comments`, `write:comments` on every path ("a fresh install being private"); the Users group's default rule allows reading [verified: models/groups.ts] |
| Metrics | `GET /_api/system/metrics` and `PUT /_api/system/metrics` (manage:system): `isEnabled`, `path`, `allowAnonymousLocal`, `allowAnonymousPrivate` (10/8, 172.16/12, 192.168/16, link-local), `allowAnonymousExternal`, `includeRuntime`, `includeWiki`; applied at once. Other callers need `read:metrics` (API key or session). While on, the path is taken from the page tree [verified: api/system.ts, models/metrics.ts, controllers/metrics.ts, helpers/network.ts] |
| Wiki metrics | `wiki_pages_total` (every site and locale), `wiki_scheduler_healthy` (1 while some instance queues scheduled jobs), `wiki_jobs_queued`, `wiki_jobs_active`, users, groups, tags, assets [verified: models/metrics.ts]. No metric of the Git target's last sync [verified: same file] |

## Gotchas

- Never force-push the branch: a remote head the wiki's agreed commit is not an ancestor of makes the next pull apply
  nothing, and the import that follows never deletes. `tests/wiki.py` checks every push of the export (no `-f`,
  `--force*`, `--mirror` or `+` refspec) and that an older commit's export never lands on top of a newer one.
- Metrics settings are written whole: `wiki-admin.py` sends the object read back with its changes, as it does for
  the security settings; whether the endpoint accepts a partial object is [unverified].
- The page count is the only health signal of the pull the metrics give; the storage status
  (`GET /_api/sites/{site}/storage/status`) needs an administrator session (`make wiki-status`).
- With `includeStorageOperations` on, the menus follow the imported tree: a new top-level page or folder of the
  export appears in the site-wide menu, a folder gets its own menu. What the live site has is
  [unverified]: check it under Administration → Navigation.
- The guest rule may have been changed by hand since installation [unverified]; `wiki-admin.py` never writes groups.

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-05 | Read the listed files of the tag 3.5.0 (raw.githubusercontent.com/requarks/wiki/3.5.0/…) | Facts above |
| 2026-12-05 | `tests/wiki.py` (removal_and_rename): two exports of a made-up repository, `git diff --name-status -M` between them | A removed document is `D`; a small renamed one `D` plus `A`; history linear |
