---
title: 'Wiki.js 3.5: Git storage pull, navigation menus, guest access and the metrics endpoint'
description: 'Wiki.js 3.5.0 from its source: what a pull applies, ignored dotfiles, menus, guests denied, metrics, and how the page list, one page, its source and its stored render are read.'
published: true
tags:
- library-reference
- current
- reference
- external
- wiki
editor: markdown
date: '2026-12-08T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# Wiki.js 3.5: Git storage pull, navigation menus, guest access and the metrics endpoint

> **ID:** REF-wiki-js-3-5-git-storage-navigation-and-metrics · **Type:** library-reference · **Status:** current · **Updated:** 2026-12-08 · **Source:** Homelab/homelab-iac · commit [bec268beb9d9](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/bec268beb9d92ee61b5d437fc006a53f41855de3/docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics.md) · `docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics.md)
>
> **Related:** [Wiki.js 3.4: requirements, container settings and migration from 2.x](/docs/reference/external/wiki-js-3-4-requirements-container-settings-and-migration-fr) · [Wiki.js documentation portal](/docs/guides/wiki) · [TASK-111 — Documentation publication to Wiki.js from every repository and the Forgejo external wiki links](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-111-documentation-publication-to-wiki-js-from-every-repository-a.md) · [TASK-088 — Wiki.js as the DokuLab documentation portal: domain navigation, provenance, several repositories, publication checks](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-088-wiki-js-as-the-dokulab-documentation-portal-domain-navigatio.md) · [TASK-029 — Wiki.js 3 on k3s showing this repository's documentation](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-029-wiki-js-3-on-k3s-showing-this-repository-s-documentation.md)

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
| What a pull applies | The diff `git diff --name-status -M -z <last agreed commit> <remote head>`, applied once; the agreed commit is stored in the database per target, remote and branch \[verified: storage.ts `changedPaths`, `publish`, `syncedCommit`\] |
| Deleted file | Status `D`: the page (or asset) is deleted from the wiki ("a commit that deleted a file deletes the page or the asset here too") \[verified: storage.ts `applyIncoming`, `removeFromWiki`\] |
| Renamed file | Status `R`: the old path is removed and the new one imported, "which is what moves a page rather than losing its history". A rename git does not recognise (under 50 % similar) arrives as `D` plus `A`: old page deleted, new page created \[verified: storage.ts; the second case observed in `tests/wiki.py`\] |
| Root README | With `mapReadmeToHome`, a root `README.md` is the home page; its deletion deletes the home page \[verified: storage.ts `removeFromWiki`\] |
| Ignored paths | Any path segment starting with a dot, or ending in `.tmp`, is never imported, diffed or deleted \[verified: storageFiles.ts `isIgnoredPath`\]. `.wiki-export.json` relies on it |
| First sync, rewritten history | With no agreed commit (new target, other URL or branch, or a remote whose history no longer has that commit, e.g. after a force push) the remote is "taken up as it stands" and nothing is applied; `importAll` then imports every file but **never deletes**: pages of files removed meanwhile stay \[verified: storage.ts `publish` (attaching), `importAll`\] |
| Pull-only queue | In `pull` mode the wiki records none of its own edits; a page edited in the wiki is overwritten by the next change of that file \[verified: storage.ts `acceptsWrites`, `publish`\] |
| Navigation storage | Menus are database rows: one site-wide menu per locale (inherited by every page) and one per tree entry that overrides it; items are `link`, `header`, `separator` or `menu` (opens another menu). Set by `PUT /_api/sites/{site}/navigation/{navId}` (items) or `PUT /_api/sites/{site}/navigation/pages/{pageId}` (mode `inherit`/`override`/`overrideExact`/`hide`/`hideExact`, optional items) \[verified: api/navigation.ts, models/navigation.ts\] |
| Navigation automations | Site settings `navigation.*`: `addPagesToParentMenu` (alphabetical), `removePagesFromParentMenu`, `createFolderMenus`, `deleteOrphanedMenus`, `migrateLinksOnMove`, `updateLabelsOnRename`, and `includeStorageOperations` (also act on what an import or a Git sync does). A site created on 3.x has all of them on; a site that predates them has them off \[verified: models/sites.ts defaults, migration `20261014075447_navigation-automation-settings`\] |
| Guests | A new install seeds the Guests group with one rule that **denies** `read:pages`, `read:assets`, `read:comments`, `write:comments` on every path ("a fresh install being private"); the Users group's default rule allows reading \[verified: models/groups.ts\] |
| Metrics | `GET /_api/system/metrics` and `PUT /_api/system/metrics` (manage:system): `isEnabled`, `path`, `allowAnonymousLocal`, `allowAnonymousPrivate` (10/8, 172.16/12, 192.168/16, link-local), `allowAnonymousExternal`, `includeRuntime`, `includeWiki`; applied at once. Other callers need `read:metrics` (API key or session). While on, the path is taken from the page tree \[verified: api/system.ts, models/metrics.ts, controllers/metrics.ts, helpers/network.ts\] |
| Page list | `GET /_api/sites/{site}/pages` ("List all pages") is "Not implemented yet — always answers with an empty list. Browse the tree instead" \[verified: api/pages.ts:478–495, the handler returns `[]`\]. The list is `GET /_api/sites/{site}/tree` ("Browse the tree"): `types=page`, `depth` 0–10 levels below the folder (root when neither `parentId` nor `parentPath`), `limit` 1–1000 (default 1000), `offset`; entries filtered by the caller's page rules, unpublished pages listed only for an editor \[verified: api/tree.ts:297–410\]. An entry (TreeItem) has `type`, `folderPath` (slash-separated, no leading or trailing slash, empty at the root) and `fileName`; the page's path is the two joined \[verified: api/schemas/tree.ts\] |
| One page | `GET /_api/sites/{site}/pages/{id or hash}` ("Get a single page"), query `withContent` (the source; answered against `read:source` or `write:pages`), `locale`, `path` (403 instead of 404 where reading is refused); 404 for a page that is not there or not readable \[verified: api/pages.ts:974–1037\]. The answer has `id`, `path`, `hash`, `title`, `description`, `editor`, `isLocked` (content and render withheld), `toc`, **`render`** (the stored HTML) and, when asked, **`content`** (the source) \[verified: api/schemas/page.ts:175–245\]. `/_api/...` answers JSON; there is no OpenAPI document \[observed: lead, 404\] |
| Path hash | `generatePathHash(str, seed = 0)`: cyrb53 over UTF-16 code units in 32-bit arithmetic, `(4294967296 * (2097151 & h2) + (h1 >>> 0)).toString(16)`; the path without a leading slash, `home` for the home page \[verified: helpers/common.ts:620–634, models/pages.ts:1334\]. `wiki-admin.py` `path_hash` is a port, checked against the JavaScript run in Node (`tests/wiki.py`) |
| Rendering | The server has no Markdown renderer: "The markdown is authored and rendered in the browser; what arrives is both the source and the HTML" \[verified: models/pages.ts:1089\]. A page imported from Git (`adoptStoredPage`) is created with `render: ''` and an updated one keeps its previous render; then `queueRerender` asks for a render "through the very same frontend pipeline, driven in a headless browser", best effort: without the Puppeteer extension it is logged `Could not queue a render for the imported page … [ SKIPPED ]` and the page stays unrendered or stale \[verified: models/pages.ts:3960–4108, 4128\]. The stored source is "Never the render" \[verified: models/storage.ts:450\] |
| Markdown render | markdown-it in the browser. A fence of `mermaid`, `plantuml` or `kroki` is left as `<pre class="codeblock-<lang>">`: it is drawn only as the body of a `::block-diagram` (or `block-plantuml`, `block-kroki`) block; alone it is "a diagram nobody has drawn" \[verified: frontend/src/renderers/shared.js:305–331\]. With the site setting `multimdTable`, tables are MultiMarkdown (`multiline`, `rowspan`, `headerless`, and the plugin's default multibody): two tables separated by one blank line become one table \[verified: frontend/src/renderers/markdown.js:456–458; observed: live, 3 pages, 2026-12-08\]; a reference definition line between them ends the first table in both modes and renders nothing \[observed: pipeline below\]. A <code>&#124;</code> in a code span of a cell: GFM splits the cell unless it is escaped, MultiMarkdown keeps the span whole and shows <code>&#124;</code> with its backslash; an HTML `<code>` with `&#124;` is one cell holding <code>&#124;</code> in both, its other punctuation as references too since MDC reads `{…}` in text as inline props \[observed: same\]. Site defaults: `allowHTML`, `lineBreaks`, `linkify`, `multimdTable` on \[verified: models/sites.ts:359–372\] |
| Diagram block | Written `::block-diagram`, then the fence, then `::` (a block whose template holds no `::` gets the two-colon fence) \[verified: frontend/src/helpers/blocks.js:126–127, 188–190; blocks/block-diagram/component.js:61–66 for the template\]. MDC renders it as `<block-diagram>` around the fence's `<pre class="codeblock-mermaid"><code>…</code></pre>`; the fence's info string after `mermaid` is ignored \[verified: shared.js:313–331; observed: pipeline below\]. The element reads the source from that `pre` and draws the SVG into its own (shadow) render in the reader's browser \[verified: blocks/block-diagram/component.js:263–285\]: the stored render holds the block and its source, never the drawing |
| Render queue | One page at a time through one browser, the drain re-queued in slices of the scheduler's task timeout; 30 s for a page to be ready \[verified: models/rendering.ts:68–74, 676–760\] |
| Wiki metrics | `wiki_pages_total` (every site and locale), `wiki_scheduler_healthy` (1 while some instance queues scheduled jobs), `wiki_jobs_queued`, `wiki_jobs_active`, users, groups, tags, assets \[verified: models/metrics.ts\]. No metric of the Git target's last sync \[verified: same file\] |

## Gotchas

- Never force-push the branch: a remote head the wiki's agreed commit is not an ancestor of makes the next pull apply
  nothing, and the import that follows never deletes. `tests/wiki.py` checks every push of the export (no `-f`,
  `--force*`, `--mirror` or `+` refspec) and that an older commit's export never lands on top of a newer one.
- Metrics settings are written whole: `wiki-admin.py` sends the object read back with its changes, as it does for
  the security settings; whether the endpoint accepts a partial object is \[unverified\].
- The page count is the only health signal of the pull the metrics give; the storage status
  (`GET /_api/sites/{site}/storage/status`) needs an administrator session (`make wiki-status`).
- With `includeStorageOperations` on, the menus follow the imported tree: a new top-level page or folder of the
  export appears in the site-wide menu, a folder gets its own menu. What the live site has is
  \[unverified\]: check it under Administration → Navigation.
- The guest rule may have been changed by hand since installation \[unverified\]; `wiki-admin.py` never writes groups.
- "Rendered" can only mean the stored render: what the reader's browser then draws from it (a diagram block, the
  page's scripts) is not in any API answer. Whether this instance has the Puppeteer extension, and so any render of
  an imported page at all, is \[unverified\]: `make wiki-verify` reports `not-rendered` for every page if not.
- The diagram block exists only while the block is enabled for the site: the sanitizer keeps a `block-*` element only
  for an enabled block, and drops the tag (keeping its content) otherwise; built-in blocks are registered enabled
  \[verified: models/rendering.ts:260–291, models/blocks.ts:408–434\]. Disabled, every diagram is `mermaid-not-drawn`
  again in `make wiki-verify`.
- A render carries no timestamp (`storeRender` writes `render`, `toc` and the search text, not `updatedAt`)
  \[verified: models/pages.ts:4145–4175\]; the only sign of a queue at work in a GET is `activeWorkers` of
  `GET /_api/system/info` (active jobs, the queue's drain among them) \[verified: api/system.ts:285\].

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-05 | Read the listed files of the tag 3.5.0 (raw.githubusercontent.com/requarks/wiki/3.5.0/…) | Facts above |
| 2026-12-08 | Read api/pages.ts, api/tree.ts, api/schemas/page.ts, api/schemas/tree.ts, helpers/common.ts, models/pages.ts, models/storage.ts, frontend/src/renderers/markdown.js and shared.js of the tag 3.5.0 (TASK-111) | Page list, one page, path hash, rendering rows above |
| 2026-12-08 | `generatePathHash` copied from helpers/common.ts and run in Node 26 against `wiki-admin.py` `path_hash` (`home`, `docs/guides/wiki`, `domains`, empty, a non-BMP character) | Equal; the values are fixed in `tests/wiki.py` |
| 2026-12-08 | This repository's export rendered with markdown-it 14 (with and without markdown-it-multimd-table 4.2.3) and read by `wiki-admin.py` `compare` | No false difference: with MultiMarkdown 3 of 134 pages differ (two tables merged), without it 1 (a code span split): real rendering defects |
| 2026-12-08 | `make wiki-verify` live (the lead; export of 815cf6bb, 154 pages) | Every page rendered; 13 differences: 10 `mermaid-not-drawn`, 3 `render` (merged tables) |
| 2026-12-08 | The wiki's pipeline in Node (markdown-it 15.0.3, markdown-it-mdc 0.2.12, markdown-it-multimd-table 4.2.3; `html`, `breaks`, `linkify` on; diagram fences as `codeBlock` writes them) over the old and the new export, both table modes | Old export: the live run's 13 differences (11 without MultiMarkdown: 10 diagrams and the split code span); new export: 0 in both |
| 2026-12-05 | `tests/wiki.py` (removal_and_rename): two exports of a made-up repository, `git diff --name-status -M` between them | A removed document is `D`; a small renamed one `D` plus `A`; history linear |
