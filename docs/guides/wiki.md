---
title: Wiki.js documentation portal
description: 'How the documentation reaches Wiki.js, its one portal: the export, what stays on Forgejo, navigation, provenance, SDK repositories, Wiki tabs, alerts, the Charcoal Titanium theme, access and backup.'
published: true
tags:
- guide
- current
- wiki
- ci
- monitoring
- forgejo
editor: markdown
date: '2026-12-08T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# Wiki.js documentation portal

> **ID:** GUIDE-wiki · **Type:** guide · **Status:** current · **Updated:** 2026-12-08 · **Source:** Homelab/homelab-iac · commit [54b4cc0e971c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/54b4cc0e971cc01b42abde1f04c1f748189d82c7/docs/guides/wiki.md) · `docs/guides/wiki.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/wiki.md)
>
> **Related:** [ADR-029 — Git and Forgejo hold the documentation; Wiki.js is its one portal](/docs/decisions/adr-029-git-and-forgejo-hold-the-documentation-wiki-js-is-its-one-po) · [TASK-129 — Wiki.js in the Charcoal Titanium theme through its supported theme configuration](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-129-wiki-js-in-the-dokulab-charcoal-titanium-theme-through-its-s.md) · [TASK-039 — Charcoal Titanium: one design system for the services' interfaces](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-039-charcoal-titanium-one-design-system-for-the-services-interfa.md) · [TASK-111 — Documentation publication to Wiki.js from every repository and the Forgejo external wiki links](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-111-documentation-publication-to-wiki-js-from-every-repository-a.md) · [TASK-088 — Wiki.js as the DokuLab documentation portal: domain navigation, provenance, several repositories, publication checks](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-088-wiki-js-as-the-dokulab-documentation-portal-domain-navigatio.md) · [TASK-029 — Wiki.js 3 on k3s showing this repository's documentation](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-029-wiki-js-3-on-k3s-showing-this-repository-s-documentation.md) · [TASK-035 — Documentation maps: hub pages generated from the repository and a wiki with a curated sidebar](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-035-documentation-maps-hub-pages-generated-from-the-repository-a.md) · [TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md) · [TASK-087 — Self-contained Plane work items and the documentation ownership model (Plane, Git and Forgejo, Wiki.js)](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-087-self-contained-plane-work-items-and-the-documentation-owners.md) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [DokuLab engineering program](/docs/architecture/dokulab-program) · [Wiki.js 3.5: Git storage pull, navigation menus, guest access and the metrics endpoint](/docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics) · [Wiki.js 3.4: requirements, container settings and migration from 2.x](/docs/reference/external/wiki-js-3-4-requirements-container-settings-and-migration-fr)

`https://wiki.doku-lab.net` (Wiki.js on k3s, the version in `image.tag`, [upgrading](#upgrading-wikijs): [`services/wiki`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/wiki/values.yaml)) is the
human-readable portal of the DokuLab documentation, and the only one ([ADR-029](/docs/decisions/adr-029-git-and-forgejo-hold-the-documentation-wiki-js-is-its-one-po)).
Git is the only source: every page is generated, the wiki never writes to Git, and nothing is maintained in the wiki
by hand. An editing workflow from the wiki would need its own reviewed decision. Behaviour of the wiki itself: [Wiki.js 3.5 reference](/docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics).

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
publication runs on `main`.

The Forgejo built-in wiki (`Homelab/homelab-iac.wiki.git`, TASK-035) is no longer published: the job has no step for
it since TASK-111. The vendored harness's own publication (`harness docs publish-wiki`) is closed by configuration,
without changing the harness: `harness.yaml`'s `wiki.token_env` names a variable that no workflow or Make target
sets, so that publication, taken back from the harness's template by mistake, gets no token. It can then neither
push nor reach `bootstrap_wiki`, which would switch the built-in wiki back on through the API (`PATCH has_wiki`) and
undo the external Wiki tab. What would turn it back on: a workflow step running `harness docs publish-wiki` with a
token in that variable or `--token-file`, or `harness update --apply` taking the template's step back.
`tests/wiki.py` (`forgejo_wiki_retired`) fails for a workflow that names the built-in wiki or its token, and runs the
harness's command with the template's environment to show the token never arrives.

## What is published

- **homelab-iac**: `README.md` (as `repositories/homelab-iac`) and `docs/` without the archive and the generated
  bulk (`docs/knowledge-map.md`, `docs/dashboard.md`). Only files Git tracks: an untracked file or anything under `.local/` is never
  read. Only regular files: a symbolic link (mode 120000, or a link on disk), a submodule, a path through a link or
  out of the repository, a document over 1 MB or not UTF-8 is left out and named in the job's log. This holds for
  the SDK repositories too, whose content the export does not review. What Wiki.js renders otherwise than Forgejo
  (Mermaid, tables, pipes in code cells) is written in the wiki's form; see "Verifying the rendered pages".
- **SDK repositories**: every repository of the [registry](/docs/architecture/dokulab-program#registry) whose status
  column has `public` as one of its comma-separated parts and whose version cell names a release tag and its commit
  (`vX.Y.Z (commit <40-character hash>)`): its tracked Markdown at that tag (README, CHANGELOG, module READMEs; not `tests/` or
  hidden folders), under `repositories/<name>/`. Read anonymously; each repository stays the owner of its
  documentation. A row that is not public or names no tag is skipped and named in the output. A public row with a
  tag but no full commit, a tag that no longer points at the pinned commit, a clone that fails or takes over two minutes (its helper processes stopped with it),
  or a checkout over 200 MB stops the export, naming the repository: a repository left out would delete its pages at
  the next pull. To publish a new release, update the registry row with the tag and its full 40-character commit
  (`git ls-remote <repository> refs/tags/vX.Y.Z^{}`, or the tag itself for a lightweight tag): the change of `docs/`
  runs the export. When the repository has a newer release tag than its row names, the export says so in its output
  (`registry row … names v1.0.0; the repository has the newer release tag(s) v1.1.0`) and still publishes the row's
  tag: a release reaches the portal through a reviewed change of its row.
- **Generated pages**: the portal home (the wiki's home page), `domains` and `domains/<domain>`, one index per
  folder.
- **Kept on Forgejo, not published** (audit A3-06): the task records (`tasks/`), milestones, history records,
  `AGENTS.md`, the knowledge map and the dashboard. Their work state is OpenProject's (ADR-027); their text is read
  on Forgejo. A link to one, or a `related` entry in a front matter naming one, leads to the file on Forgejo; the
  portal home links each of them.

Page count of the export of this commit (TASK-111): 147 pages (101 documents of homelab-iac, 20 of the six SDK
repositories, 26 generated), against 294 before (246 documents of homelab-iac, 114 of them task records and 28
milestones, `AGENTS.md`, the knowledge map and the dashboard).
- `.wiki-export.json` at the branch root: the commit of each repository and the number of pages. The wiki ignores
  files whose name starts with a dot.

## Navigation

The home page is arranged by audience (`AUDIENCES` in the export): **using the platform**, **operating it**,
**developing the SDKs**, **decisions**, **reference**. Each lists its entry documents and its domains; "developing
the SDKs" also lists the repositories with their published revision and their registry status (a repository being
retired says so), "reference" the maps of `docs/hubs`; a last section links what is kept on Forgejo. Every domain
belongs to exactly one audience. A document belongs to each domain one of whose terms is among its
`tags` or `topics`, or matches its `type` (`DOMAINS` in the export). A domain no document names has no page. The maps
are listed under their subject, not as procedures. To file a document in a domain, give it a matching tag or topic;
do not edit a list. `tests/wiki.py` fails for a domain in no audience or in two, an audience entry that is not a
published document, a domain entry that leads nowhere, a domain page that differs from the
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

Seen once (2026-12-07, Wiki.js 3.5.0, cause not established in its source): the export removed a page together with
every page of the directory of the same name (`tasks.md` and `tasks/*.md`); the pull deleted 146 of the 147 pages and
left `tasks`, which the tree held both as a page and as a folder. A later pull changes nothing, since the branch no
longer differs, and `make wiki-status` reports one page more than the export. The lead removed that one page as the
wiki's administrator, by its id, after reading it back (`GET`, then `DELETE /_api/sites/<site>/pages/<id>`): the
wiki then held the export's page count again. When a directory and its index page leave the export together, check
the count after the pull.

Live check (the lead): after the first export of TASK-088 is pulled, `make wiki-status` must report the same number
of pages as the export. The old home page `README.md` becomes the portal; the repository README moves to
`repositories/homelab-iac`. Then delete or rename a document on `main` and check that its old path answers "page not
found" after the next pull.

## Failure detection

| Failure | Signal | Alert |
|---------|--------|-------|
| Export failed or did not run | `windmill/f/wiki/freshness` (every 15 minutes, read-only, anonymous; its code is the script itself, published by `make windmill-push` from a reviewed commit, nothing downloaded at run time) compares the commit in `.wiki-export.json` against the commits on main's first-parent line that touch the export's paths. Pushes `homelab_job_*{job="wiki-publication"}`; while behind, the last success is the time the check first saw the oldest pending commit (kept in the script state; without a state, that commit's time on the first-parent line), so a commit written hours before its merge does not fire the alert | `AutomationJobStale` (behind for 30 minutes), `AutomationJobFailing` (the check failed 3 runs in a row) |
| Wiki's pull stale or failing | The wiki's own `/metrics` (turned on by `make wiki-configure`, anonymous from private addresses, scraped by Alloy from the Service; the route does not serve `/metrics`): `wiki_pages_total` against `homelab_wiki_export_pages` | `WikiPagesNotPulled` (different for an hour) |
| Metrics endpoint off or refused (the rule above would be blind) | `up{job="wiki"}` | `WikiMetricsMissing` (0 or absent for 30 minutes) |
| Wiki scheduler stopped (no pull at all) | `wiki_scheduler_healthy` | `WikiSchedulerStopped` |
| Wiki down | access probe of `wiki.doku-lab.net` (TASK-104; the `web` probe `wiki` was retired with it) | `AccessNotAsDeclared` |

No credential is added anywhere: the repository is public, VictoriaMetrics' import API and the wiki's metrics
endpoint take anonymous requests from the cluster. A page edited by hand in the wiki is overwritten by the next change
of its file. A page created by hand makes `WikiPagesNotPulled` fire. Both are intended.

## Verifying the rendered pages

`make wiki-status` and the alerts compare page counts: they prove that the publication ran, not that the
documentation reads right. `make wiki-verify` (TASK-111) compares the pages themselves, read-only:

```
scripts/secrets.py run /wiki -- make wiki-verify                               # exit 1 on any difference
scripts/secrets.py run /wiki -- make wiki-verify WIKI_VERIFY_FLAGS=--json      # details in .local/wiki-verify.json
```

It reads the branch `wiki` anonymously (a shallow clone without credentials: the tree the wiki pulls, with its
`.wiki-export.json`), signs in as the local administrator (`WIKI_ADMIN_PASSWORD` from the environment, never an
argument, never printed), and from then on sends only `GET`: `wiki-admin.py` refuses any other method once the
comparison has begun. It lists the wiki's pages through the tree and reads each exported page by the hash of its path
with its stored source and stored render ([Wiki.js 3.5 reference](/docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics)).
It prints one summary line, then one `path<TAB>kind` line per difference:

| Kind | Meaning |
|------|---------|
| `manifest` | `.wiki-export.json` does not count the branch's pages |
| `missing` | an exported page the wiki does not have |
| `extra` | a wiki page outside the export (made by hand, or left by a pull: see "Removed and renamed pages") |
| `folder-without-page` | a folder of the wiki's tree with no page at its own path, so its menu entry answers "This page does not exist yet" (the menu links a folder to the page at its path). The export writes an index for every folder it creates, so this is a folder an earlier export left behind with its menu item, such as `/tasks` and `/milestones` since task records stay on Forgejo. The detail gives the entries it still holds; one that holds none is removed in the wiki (its file manager, or Administration → Navigation for the menu item): Git holds nothing of it |
| `title` | the title differs from the export's heading |
| `source` | the stored source differs from the export: the pull did not apply |
| `not-rendered` | the page has no stored render |
| `render` | the stored render's headings, table cells (their words), code blocks (exact text) or link targets differ from the export: stale, or the Markdown rendered otherwise than meant |
| `table-as-text`, `fence-as-text`, `frontmatter-as-text` | a table left as pipe text, a fenced block left as backticks, front matter shown as text |
| `mermaid-not-drawn` | a Mermaid fence outside a diagram block, or the block's markers shown as text. The diagram itself is drawn in the reader's browser, so this proves the block form is stored, not the drawing |
| `unresolved-link` | a link in the render that leads to no page of the wiki |
| `soft-break` | the render's paragraphs or list items hold more `<br>` than the source asks for there (two trailing spaces, a backslash or a `<br>` tag, outside tables and code, indented code included): a plain newline shown as a line break, because the site's `lineBreaks` option was on when the page was rendered (see "Markdown options"). Counted per page and per kind of container, list items apart from other paragraphs, so that a break one asks for cannot hide another's; not placed: the detail gives the counts. A source's own breaks are not reported here; the browser check reports every one (below) |
| `text-lost` | a text in braces of the stored source is not in the render's text (outside code): taken by the renderer, see below; the literal text is searched, so another copy hides a loss and Markdown inside the braces reads as lost |
| `brackets-lost` | a bare `[text]` in the stored source whose text the render shows without its brackets (an inline span): a page exported before the export escaped them. It sees only bare pairs, never an escaped one; Markdown inside the brackets, or another copy, hides a loss |
| `escape-not-shown` | an escaped `\[text\]` in the stored source (as the export writes it) whose text the render shows without its brackets: the escape did not render; bounded as `brackets-lost` |

The defect kinds are those the export can produce; it writes no image and no admonition, and `tests/wiki.py` fails
when an exported page holds one, so that a kind is added with it.

**What it proves:** every exported page is in the wiki with the export's title and source, nothing else is, and the
HTML the wiki stores for each page holds the export's headings, table cells, code and links without the listed
defects.

**What it does not prove:** what a reader's browser draws. Wiki.js renders Markdown only in a browser; a page imported
from Git gets its HTML from a render queue that drives a headless browser (the Puppeteer extension), and has an empty
render, or after a change the previous one, until that runs. `verify` checks that stored render, so on an instance
without the extension it reports every page `not-rendered`: that is the finding, not a fault of the check. It does
not check styling, the diagrams a block draws, the navigation or search, pages deeper than ten levels in the extra
check (they are read by path but not listed), or access rights (it reads as the administrator; guests are denied).

**After a pull.** The stored source changes at the import; the render lands when the queue has rendered the page,
one page at a time through one browser (up to 30 s a page before it gives up on it). Until then a page shows its
previous render (`render`) or, if new, none (`not-rendered`). The render carries no timestamp, so one run cannot tell
stale from wrong: while the wiki runs jobs, the summary line says so ("renders may still be queued"); a difference
that is still there once no job runs is wrong.

**First live run (2026-12-08, export of 815cf6bb, 154 pages, 8 s):** every page had a stored render; 13 differed,
the two kinds the Wiki.js source predicted: ten pages kept their Mermaid fence as code, and on three pages two tables
merged into one (the site's `multimdTable` setting, on by default, continues a table across a blank line). The export
now writes those in the wiki's own forms (`for_the_wiki` in `scripts/wiki-export.py`, the exported tree only; the
repository's Markdown stays GFM for Forgejo):

- a Mermaid fence inside a diagram block: `::block-diagram`, the fence unchanged, `::`;
- between two tables that only blank lines separate, the line `[//]: # (end of table)`: a reference definition, which
  ends a table under either table setting and renders as nothing (no HTML needed);
- a code span holding a `|` in a table row as `<code>…</code>` with its punctuation as character references: one
  cell holding `|` under either table setting (GFM splits a bare `|` and MultiMarkdown shows an escaped one with its
  backslash). This needs the setting `allowHTML`, on by default; without it the tags would show and `verify` reports
  the cell. One page had bare pipes in such a span, which split the cell on Forgejo too: fixed in
  [the OpenProject guide](/docs/guides/openproject) (check 3 of the post-deployment table).

**Braces are written as code.** The wiki's renderer silently drops text in braces outside code (`truenas_info{version}`
renders `truenas_info`: [reference](/docs/reference/external/wiki-js-3-8-1-text-in-braces-markdown-it-mdc-and-markdown-it)),
so the export stops at every `{` outside a code span or fenced block, naming `file:line`: write the expression as code,
fenced rather than indented. An SDK repository's page only warns (repository, file, line) and is published unchanged.
**Square brackets are escaped by the export.** The same renderer shows a bare `[text]` as a span without its brackets;
the export writes such pairs `\[text\]` (links, references, footnotes, task lists and code untouched): write them plainly in Git.

After publication (the lead), the escaped form, which only the source proves:

- (a) an escaped pair in a paragraph, a table cell, link text and emphasis shows its brackets;
- (b) a heading with an escaped pair: its anchor, and the page title;
- (c) a bare URL with brackets still links.

### In a browser: `make wiki-browser-check`

What `verify` cannot see, a reader's browser shows: `scripts/wiki-browser-check.py` drives a headless Firefox and reads
each page after the wiki's scripts ran (TASK-111, TASK-129). Run on the operator workstation, where the Firefox snap
and its `geckodriver` are installed:

```
scripts/secrets.py run /wiki -- make wiki-browser-check                                   # exit 1 on any failure
scripts/secrets.py run /wiki -- make wiki-browser-check WIKI_BROWSER_PAGES="docs/guides/openproject"   # more pages
```

It visits, as a visitor without a session, the home page (it must show the sign-in) and the sign-in page, follows the
Authentik control (it must reach `AUTHENTIK_URL`'s host, `auth.doku-lab.net`; nothing is entered), then signs in as
the local administrator from the page, the one call that is not a `GET` (`PUT /_api/sites/{site}/auth/login`, as
`wiki-admin.py` does; `WIKI_ADMIN_PASSWORD` from the environment, never an argument, never printed or written). It
then reads the default pages (the portal, `docs/home`, `docs/hubs/architecture-map`, `docs/guides/wiki`: a diagram,
tables, code and prose links between them) and those named, then every address of the side menu.

- **Its own browser.** Firefox runs with a fresh profile in a directory of its own (`geckodriver --profile-root`, a
  `wiki-browser-check-*` directory under `~/snap/firefox/common`, never the operator's profile). Geckodriver and
  Firefox get only what they need of the environment (`PATH`, `HOME`, the locale, `XDG_*`, the display): none of the
  values `secrets.py run` exports; the password reaches the page only as the sign-in script's argument.
- **Its own driver.** Geckodriver listens on `127.0.0.1:4477`; when that port is taken the check stops (exit 2) and
  says so. Before anything else is sent, the new session's `moz:profile` must lie under this run's profile directory
  (compared by path components, so a sibling `<root>-x/…` is not under it): otherwise another account's or run's
  geckodriver answered, and the check stops (exit 2) without sending the password or ending that session. This is a
  collision guard, not proof against a hostile local process, which can answer with any profile path it likes.
- **Cleaned up.** The browser is closed and the profile, with the session cookie, removed before the facts are
  written, on a normal end, a failure, Ctrl-C, SIGTERM or SIGHUP. SIGKILL runs nothing: it leaves the profile
  directory, a running geckodriver, which keeps the port (the next run stops on "port 4477 is taken"), and its
  headless Firefox. End them as the account that ran the check, typed in its own shell (look first with `pgrep -a`
  and the same arguments):

  ```
  pkill -u "$USER" -f '^[^ ]*geckodriver --port 4477 --profile-root [^ ]*/wiki-browser-check-[^ /]+$'
  pkill -u "$USER" -f '^[^ ]*firefox[^ ]* .*-profile [^ ]*/wiki-browser-check-[^ /]+/'
  ```

  Both patterns are anchored at the start of the command line, so they cannot match a shell or `sudo` that runs
  them (its command line starts with its own name), and the first names the port followed by `--profile-root`, so it
  cannot match a geckodriver on 44770 or one started otherwise. Neither can match a person's own Firefox: that one is
  not started with `-profile` under a `wiki-browser-check-*` directory (the snap's own profiles live in
  `~/snap/firefox/common/.mozilla`), and `-u "$USER"` keeps to this account. Firefox's content processes carry no
  profile path and end with their parent. The next run that finds the port free removes the
  `wiki-browser-check-*` directories older than ten minutes, owned by this account and not links (no live run can
  exist then); to do it at once: `rm -rf ~/snap/firefox/common/wiki-browser-check-*`.
- **Its output.** Facts and full-page screenshots go to `.local/wiki-browser/` (`facts.json`, one PNG per page);
  `wiki-browser-check.py --facts .local/wiki-browser/facts.json` evaluates a recorded run again without a browser,
  and first prints that run's start time and address.

One line per failure (`FAIL <where>: <kind>: <detail>`), then the summary as the last line:

| Kind | Fails when |
|------|------------|
| `unsettled` | the page's text kept changing or a spinner showed for 30 s (20 s for a menu address) |
| `not-found` | a page or a menu address answers "This page does not exist": the sentence outside the page's content (`.page-contents`), where the wiki puts its own notice. A page that quotes the sentence, as this guide does, is not reported |
| `no-content` | a page or a menu address whose content container (`.page-contents`) is absent or holds no text, whatever the wiki says: a missing page whose notice the check did not recognise (another wording, or a notice inside the container) still fails |
| `diagram` | a `block-diagram` with no drawing in its shadow root (its error text in the detail), a Mermaid fence shown as code, or no diagram block at all on a page whose source in this repository has a Mermaid fence |
| `pipe-table` | a paragraph or list line that is a row of pipes: a table not rendered as one (a list item's own code, nested lists and paragraphs are not its line) |
| `empty-code` | a code block without text |
| `backslash` | a visible backslash before a bracket, outside code |
| `soft-break` | a `<br>` inside a paragraph or list item (tables and code apart): the site's `lineBreaks` on, or a render made while it was. It cannot tell a break the source asks for (two trailing spaces, a backslash, a `<br>` tag) from a soft one: the exported pages ask for none (see "Markdown options"); an SDK page that does fails here, and `wiki-verify` says whether it was asked for |
| `colour` | the computed colour of the content text, a prose link, a code block or a table head (`thead`, the bar; its `th` cells are transparent upstream) differs from the palette (`tokens.json` through `theme.css`), or no page showed one |
| `anonymous` | a visitor without a session is not sent to the sign-in |
| `sso` | no Authentik control, or it leads elsewhere than the Authentik host |
| `menu` | the side menu held no address |

When the wiki reads as it should, the last line is `wiki-browser-check: PASS: <n> page(s), <m> menu address(es)`
(exit 0); otherwise `wiki-browser-check: FAIL, <k> problem(s): …` (exit 1).

**Live, first the negative control:** `scripts/secrets.py run /wiki -- make wiki-browser-check
WIKI_BROWSER_PAGES=zz-no-such-page` must list `FAIL /zz-no-such-page: not-found: …` (or, if the notice is worded or
placed otherwise, `FAIL /zz-no-such-page: no-content: …`) and end `wiki-browser-check: FAIL, …` with exit 1. A run
that passes that page proves the check blind: stop and correct it before trusting a PASS. The evaluation is tested offline against
recorded facts (`tests/wiki-browser.py`); the browser run itself needs the live wiki and is the lead's.

The `multimdTable` setting is left as it is: no exported page uses a MultiMarkdown table feature (no `||` colspan,
`^^` rowspan, headerless or multi-line rows), and the forms above do not depend on it. The same export rendered with
the wiki's pipeline (markdown-it 15.0.3, markdown-it-mdc 0.2.12, markdown-it-multimd-table 4.2.3, the site's
defaults) gives the old tree's 13 differences and none for the new one, with the setting on or off.

## Markdown options

The repository's Markdown is written for CommonMark and GFM, as Forgejo reads it. A new Wiki.js site reads it
otherwise: the lead's browser check (2026-12-08) showed every wrapped source line as a line break ("… its one
dependency, PyYAML, / comes / from PyPI:"), because the site's `editors.markdown.config` has `lineBreaks: true`. Those
options are now owned by `scripts/wiki-admin.py` (`MARKDOWN`), planned and applied like the theme:
`make wiki-markdown` reads and prints what would change. `make wiki-markdown-apply WIKI_MARKDOWN_APPROVED=yes` (and
`make wiki-configure`, as one of its steps) reads the site's whole `editors` object, writes a copy of it to
`.local/wiki-editors-<time>.json` (mode 0600; site state, no secret; the path is printed), changes only the keys of
`editors.markdown.config` that differ, sends the whole object back and requires to read back exactly what it sent,
naming the first key that differs otherwise. Sending the whole object is right whether the server merges an update
onto what it holds (what 3.8.1's `models/sites.ts` does, read in the source, not observed) or replaces it: the other
editors and options (asciidoc, `isActive`, `multimdTable`, `quotes`, …) go back as they were. To put a copy back:
`make wiki-markdown-restore WIKI_MARKDOWN_BACKUP=.local/wiki-editors-<time>.json` (a plan), then the same with
`WIKI_MARKDOWN_APPROVED=yes` (`wiki-admin.py markdown --restore <file> --apply`; it saves the current editors first and
reads back the same way). It takes only such a copy: a file named `wiki-editors-*.json` directly in `.local/`, not a
link. A site that answers no `editors.markdown.config` (another version, or an answer not the expected one) stops the
update before anything is sent or saved; a PUT the wiki refuses names the copy saved just before it.

What each option does, read in Wiki.js 3.8.1's `frontend/src/renderers/markdown.js` and its modules, and the value set:

| Option | What the renderer does with it | Set |
|--------|--------------------------------|-----|
| `lineBreaks` | markdown-it's `breaks`: a single newline inside a paragraph becomes `<br>`. Git and Forgejo read it as a space; the sources wrap at about 120 columns | `false` |
| `underline` | `modules/markdown-it-underline.js` renders emphasis written `_text_` as `<u>` instead of `<em>` | `false` |
| `wikiLinks` | `modules/markdown-it-wikilinks.js` takes a MediaWiki link (a page name in double square brackets) as a link to that page, or to a glossary term; Forgejo shows the text. The export escapes such pairs anyway | `false` |
| `typographer` | off by default; on, markdown-it rewrites straight quotes and `--` that Git shows as written | `false` (as it is) |
| `allowHTML` | raw HTML in Markdown is rendered (sanitized) | `true`: the export writes a table cell's code as an HTML `<code>` element |
| `linkify` | a bare URL becomes a link | `true`: GFM autolinks it too |

Left to the site: `multimdTable` (see "Verifying the rendered pages": no exported page depends on it), `quotes` (used
only by the typographer), `tabWidth` and `minimap` (the editor), `cjkFriendly` and `inlineMath` (syntax the sources
do not use).

**No source relies on a single newline showing as a break** (checked on the export of this change, 2026-12-08): a
scan of every exported page's paragraphs, list items and blockquotes outside code for a short line without closing
punctuation followed by another line found only prose wrapped at the column limit, lines before a list (which
interrupts the paragraph either way) and continuation lines of list items; no paragraph of three or more short lines;
the explicit breaks (two trailing spaces, a backslash) occur only inside code blocks. The SDK repositories' pages were
not scanned offline (`make wiki-verify` reports a stale one as `soft-break`, see below).

**The stored renders keep the options they were made with.** Wiki.js renders Markdown only in a browser: a page's
HTML is stored when it is rendered, and an import renders a page only when its content changed. So after the options
change, the export's pages are rendered again through the wiki's route for it: `make wiki-rerender` counts them (the
pages of the branch `wiki` the wiki holds, by path; one it does not hold yet is counted apart: `make wiki-sync`
first), `make wiki-rerender-apply WIKI_RERENDER_APPROVED=yes` queues one render per page (`POST
/_api/sites/{site}/pages/{id}/render`). A page made by hand in the wiki is not ours and is left alone unless
`WIKI_RERENDER_FLAGS=--all` asks for every page the tree lists. The command stops at the first refusal and names the
status it got: 401 (the session), 403, 404, 429 (the route's rate limit: run again later, it queues every page again),
503 (no Puppeteer extension: use Administration → Utilities → Rerender All Pages, which renders in the administrator's
own browser). Then wait for `make wiki-status` to show `jobs running: 0`, and run `make wiki-verify`. Ask at most
once a minute: every `wiki-status` signs in, and the wiki's sign-in limit answered 429 for six minutes to a poll
every 15 seconds (observed 2026-12-08; 166 pages were rendered in under ten minutes).

**Read in the source, not observed** (Wiki.js 3.8.1, `api/pages.ts` RE-RENDER PAGE, `helpers/rateLimit.ts`,
`models/rendering.ts`, `api/system.ts`; the lead corrects this paragraph once seen live): the route answers 202 and
the queue renders one page at a time through one headless browser, up to 30 s a page; it answers 503 without the
Puppeteer extension; the administrator (`manage:system`) is exempt from its rate limit; `activeWorkers` in
`/_api/system/info`, which `wiki-status` prints as "jobs running", counts the render queue's drain among the wiki's
jobs; and once it is 0 after a rerender, `make wiki-verify` reports no `soft-break`.

## Theme (TASK-129)

The wiki wears the DokuLab design system, Charcoal Titanium ([tokens](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/_shared/theme/tokens.json)),
through Wiki.js's own theme configuration first and a small stylesheet for what that cannot reach. Both are data in
this repository and are applied by `scripts/wiki-admin.py`. Nothing is clicked, and no upstream file is patched.
The theme is stored with the site in the wiki's database, so it survives a restart, a rebuild of the pod and an
upgrade. A rebuilt wiki gets it again from `make wiki-configure`.

**Settings** (`PUT /_api/sites/{site}/theme`, read back from `GET /_api/sites/{site}`; `THEME_*` in
`wiki-admin.py`). Every colour is named by its token, never typed:

| Setting | Value | Why |
|---|---|---|
| `dark` | `true` | the site's default appearance; each reader can still choose (below) |
| `colorHeader`, `colorSidebar` | `canvas`, `sidebar` | the system's chrome |
| `colorPrimary` | `fg-disabled` | the primary colour is the fill of solid buttons, which carry a **white** label (frontend `WBtn.vue`), and the title and link colour in the light theme: a neutral grey reads at 5.8:1 in both roles. The system's own `action` (a near-white) would leave a white label unreadable. |
| `colorSecondary` | `surface-active` | the fill of secondary buttons, also with a white label |
| `colorAccent` | `warning` | a muted ochre for the few accents (highlight flash), no bright blue or orange |
| `codeBlocksTheme` | `""` | no highlight.js theme: code takes the palette the stylesheet sets |
| `baseFont`, `contentFont` | `inter` | Geist, the system's face, is not one Wiki.js offers; Inter is the next face of the tokens' stack |
| `underlineLinks` | `true`, **3.8.1 and later only** | see links below; sent only when `/_api/system/info` reports 3.8.1 or later |
| `injectCSS` | [`services/wiki/theme.css`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/wiki/theme.css) | the adapter, below |

Layout settings (`contentWidth`, `sidebarPosition`, `tocPosition`, `showPrintBtn`, …) and `injectHead`/`injectBody`
are not sent, so they keep whatever the wiki has. The theme is merged onto what is stored, so a run writes only the
settings that differ. The update is read back, and a setting the wiki does not keep stops the run.

**Stylesheet** ([`services/wiki/theme.css`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/wiki/theme.css), its tokens block generated by
`scripts/theme.py` like the other adapters). Wiki.js adds it last in `<head>` on every page. It uses three selectors,
all from `frontend/src/css/_page-contents.scss` and `frontend/src/App.vue` and identical at 3.5.0 and 3.8.1:

| Selector | Upstream source | What it sets |
|---|---|---|
| `.body--dark .page-contents` (under `@media not print`) | `_page-contents.scss`: the dark block `@at-root .body--dark & { @media not print { … } }` of `.page-contents` (3.5.0 l. 301, 3.8.1 l. 350); `body--dark` is toggled by `App.vue` `applyTheme` | Wiki.js's own custom properties of page content, nothing else: text and rules, links, code surface and token colours (`--content-code-*`), tables (header, rows, rules), callouts and blockquotes (`--content-info…important`). Only names the upstream file declares, listed in [`wiki-js-content-variables.txt`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/wiki/wiki-js-content-variables.txt) (60, the same at both tags). |
| `.page-contents a` | `_page-contents.scss`, LINKS: `a { … text-decoration: none }` (3.5.0 l. 762, 3.8.1 l. 811) | Upstream's own declaration for the reader's Underline Links setting, at the same specificity and later. Links that upstream keeps plain on purpose through a more specific rule, such as a footnote number or the back reference, stay plain. |

No JavaScript, nothing hidden or moved, no `!important`, and no `--q-*` brand variable is touched. `tests/theme.py`
checks this and computes the contrast from the tokens. Body text, secondary text, links, code, each code token colour,
the table header and the callouts all clear WCAG AA (4.5:1) on the surfaces the stylesheet gives them. The white
label on the primary and secondary buttons does too.

**Links.** In this system a link's colour (`series-1`) is too close to the text (2.1:1) to mark the link by colour
alone, which WCAG 1.4.1 forbids. So every link in page content is underlined. On 3.8.1 the site setting
`underlineLinks` does this as well, and also covers places outside page content. 3.5.0 has no such setting, only each
reader's own setting, so there the stylesheet's rule does it.

**The reader's appearance preference still works.** `App.vue` follows the reader's own Appearance setting (profile)
before the site's: *Site* takes the site's `dark` (on), *Light* or *Dark* overrides it. The stylesheet themes page
content only in the dark theme. A reader who chooses Light gets Wiki.js's light palette with the neutral grey primary
for titles and links, readable on white. This was chosen over a second, light Charcoal palette, which the design
system does not define. Print always uses the light palette, as upstream does. The reader's other accessibility
settings are left alone: text size, reduced motion, Underline Links, and the colour-vision adjustment, which remaps
the brand colours and switches code to the `github` style.

**3.5.0 (live) and 3.8.1 (TASK-128).** The theme API, the 60 content properties, the dark block and the classes are
the same. 3.8.1 adds the `underlineLinks` setting, and its `App.vue` turns `body--underline-links` on from either the
reader's or the site's setting. `wiki-admin.py` sends that setting only to 3.8.1 or later, so after the upgrade
`make wiki-theme` shows it as the one change to apply. Nothing else changes for this theme.

**Run live** (the lead; nothing here needs a new secret):

```bash
scripts/secrets.py run /wiki -- make wiki-theme                               # reads only: what would change
scripts/secrets.py run /wiki -- make wiki-theme-apply WIKI_THEME_APPROVED=yes # writes what differs, reads it back
scripts/secrets.py run /wiki -- make wiki-theme                               # expect "theme: unchanged"
```

**Acceptance** (a browser, signed out, then signed in; dark unless stated):

1. The landing page: the header and sidebar are charcoal, there is no blue bar, and the title and text are readable.
2. Navigation: the sidebar tree, breadcrumbs and the table of contents. Upstream's dark ramp is expected here (below).
3. An infrastructure page and an SDK page: links are underlined and pale steel, the page title is near-white,
   rules are subtle.
4. Search: type a term; the results panel is readable. Its surface is upstream's.
5. A page with tables: the header is a step above the rows, rows alternate, the text is near-white.
6. A page with Mermaid: the diagram is drawn in Mermaid's own dark theme and stays readable.
7. A page with code: the surface is charcoal, the token colours are muted series colours, and there is no highlight.js theme.
8. A narrow window (≈ 400 px): the layout reflows as upstream's does, nothing overflows, and tables scroll.
9. The login page: forced dark, charcoal header, grey primary button with a white label, upstream background image.
10. Profile → Appearance → Light: the page switches to the light palette and stays readable. Set it back to *Site*.

**Code blocks and table heads, as upstream draws them (checked in 3.8.1's `css/_page-contents.scss` and `App.vue`):**

- `codeBlocksTheme` stays empty on purpose. With a name, `App.vue` (`applyCodeBlocksTheme`) injects that
  highlight.js theme inside `.page-contents`, where it wins over the fallback palette by coming later. With none,
  nothing is injected and the fallback palette paints the tokens (`.hljs-comment`, `.hljs-keyword`, … in
  `_page-contents.scss`) from the `--content-code-*` properties the adapter sets from the tokens (`theme.css`:
  comment and meta `fg-muted`, keyword `series-6`, string `series-3`, number and type `series-2`, title `series-4`,
  attribute `series-1`, addition `success`). No highlight.js theme is the palette, so any name would replace it. A
  reader with a colour-vision setting gets `github` whatever the site says (upstream, `App.vue`).
- A table head's cells are transparent on purpose. `_page-contents.scss` paints the head as one bar on `thead`
  (`--content-table-head`, a gradient to `--content-table-head-grade`) and sets `thead th { background-color:
  transparent }` so that the cells do not tint over it, column by column. The adapter sets both to `surface-active`
  and the head's text to `fg`. So `th` reads `rgba(0, 0, 0, 0)` and `thead` holds the colour; only a row header in the
  body (HTML, which the export does not write) keeps a `th` wash of its own. `make wiki-browser-check` reads `thead`.

**Not themed, and why:**

- **The administration** (`/_admin`): `App.vue` gives it fixed brand colours (`ADMIN_COLORS`, a blue, a green and
  an orange) whatever the site's theme says. There is no setting for them, and overriding `--q-*` would need
  `!important` against an inline style. It is upstream's choice.
- **The surfaces around page content** (page background, breadcrumbs, cards, dialogs, menus, the search panel):
  Wiki.js's own dark ramp (`#0d1117`…, a cool near-black). Wiki.js exposes no setting or custom property for them.
  Reaching them would take Quasar and Tailwind utility classes, which are not stable selectors. The contrast of the
  themed content stays above AA on that ramp as well (`tests/theme.py` checks the page background `#0d1117` too).
- **The version view's band** (a page's history): indigo on purpose upstream, to mark "this is a record".
- **Mermaid drawings**: the `block-diagram` element draws in its own shadow root, with only a Mermaid theme *name*
  (`auto` → `dark`/`default`). There is no theme variable a page's CSS can set, and a stylesheet cannot reach into a
  shadow root.
- **Logo and favicon**: there is no shared DokuLab mark in the repository. The only marks are Forgejo's Git mark,
  which belongs to that service, and Homepage's and Authentik's upstream marks. Wiki.js's defaults stay. When a
  DokuLab mark exists, it goes up through `PUT /_api/sites/{site}/images/{logo|favicon}` in the same tool.
- **Fixed state colours** (`--q-positive`, `--q-negative`, used by notifications): fixed in `App.vue`, with no
  setting for them.
- **The top bar's icon buttons** (`components/HeaderNav.vue`, 3.8.1): each button names a Quasar colour in its
  template: New page `la:plus-circle` `blue-4`, Library `mdi:museum-outline` `positive`, Inbox `mdi:inbox-full`
  `amber` (its badge `negative`), Administration `la:tools` `pink`; search, appearance and sign-in are `white`. A
  `color` prop is a Quasar class (`text-blue-4`, …), not a theme setting or a custom property, and those classes are
  not stable selectors: upstream's choice, as for the administration.
- **The font**: Geist is not shipped by Wiki.js and is not loaded from elsewhere, so Inter stands in.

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

Requirement for [TASK-070](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha.md): the wiki
database `wiki` on the shared PostgreSQL holds settings, accounts, sign-in methods, menus, the Git storage's agreed
commit and page history. It is covered by the PostgreSQL backup; no separate dump is needed. Configuration:
`services/wiki` and `scripts/wiki-admin.py` in Git, the Secret `wiki-secrets` re-created from Phase `/wiki` and
`/postgresql` by `make wiki-deploy`. Uploaded assets: none. The Git target carries pages only, the deployment has no
volume, and `wiki_assets_total` reports any asset uploaded by hand; such an asset would be in the database and the
PostgreSQL backup.

The wiki is not needed to recover anything: every page is generated from Git and readable there, and the wiki runs
on k3s with nothing outside it depending on it. A wiki lost with its database is rebuilt by `make wiki-deploy`, then
`make wiki-configure` (configure, sync, import of the whole branch).

## Upgrading Wiki.js

**How a new version arrives.** Renovate proposes it; nobody edits the pin by hand. The chart
(`services/argocd/apps/wiki.yaml`, OCI `ghcr.io/requarks/charts/wiki`) and the image (`services/wiki/values.yaml`,
`image.tag` and `image.digest`) come in **one** pull request, "Wiki.js chart and image" (the `groupName` rule in
`renovate.json`), at the same version, the image pinned by the digest of that tag. The chart is built with its
`appVersion` equal to its version, and its `wiki.imageRef` runs `repository@digest` when `image.digest` is set, writing
`image.tag` only into the label `app.kubernetes.io/version` (the reason the digest has its own key). Renovate's
`helm-values` manager reads `repository` and `tag` but never a separate `digest`, so a regex manager in `renovate.json`
reads and rewrites the three lines together, and `helm-values` is switched off for this one file. Without that, the
image was invisible to Renovate and a chart update would have left it at the old version. `tests/renovate.py` checks
the extraction, a replacement round trip and the group; `tests/wiki.py` checks that the rendered Deployment runs the
digest with the chart's version in its label. A local dry run of Renovate 45.14.1 on this configuration (TASK-128,
2026-12-08) found exactly one branch, `renovate/wiki.js-chart-and-image`: chart 3.5.0 → 3.8.1 and image 3.5.0 → 3.8.1
at `sha256:6cca7e54…dc674`. The shared preset's schedule and three-day minimum release age apply.

**Reading the pull request before merging (3.5.0 → 3.8.1, reviewed 2026-12-08 from the release notes and the
upstream source of both tags):**

- **Database migrations: seven, forward only.** Wiki.js 3.x applies Drizzle migrations at start
  (`backend/core/db.ts`); a migration is a `migration.sql` with no down step, so none is reversible by the
  application. Schema additions with defaults: `pages.isTemplate` with an index, `storageOutbox.batchId`,
  `importSessions.editor`. Data rewrites: custom blocks get a version (`block-versions`; this wiki has none), the
  theme gets `underlineLinks: false`, waiting notification events replace `page.publishState` with `page.isLive`, and
  **`unique-folder-paths` deletes duplicate folder rows** created by concurrent writes, re-points their menus, then
  adds a unique index. That last one is a repair, and it cannot be undone without a restore.
- **Configuration: nothing this deployment uses changed.** The chart (`dev/chart`), its default values, the
  server's configuration schema (`backend/core/config.ts`, `config.sample.yml`) and the OIDC module are byte-for-byte
  the same at both tags. The interfaces `scripts/wiki-admin.py` uses are unchanged or only extended: the tree
  (`backend/api/tree.ts` the same; the tree schema gains `isFeedbackIdea`), the pages endpoints (a new
  `…/pages/templates`, `isTemplate` and `locale` added to answers), the navigation API and the metrics model the
  same, the Git target's pull and import the same (its changes batch the commits of the push direction, which this
  pull-only target does not use). The sign-in callback keeps the page a login started from (`from`); the login
  itself is unchanged.
- **Rendering: nothing the export works around changed.** The Markdown renderer (`frontend/src/renderers/markdown.js`)
  gains only an optional CJK emphasis module; its other modules, the fence helper, the HTML sanitizer and the
  front-end dependencies (`frontend/package.json`: markdown-it, its multimd-table plugin, Mermaid) are the same; the
  diagram block gains only a `version` field. The 3.7.0 fix "table attributes line handling" (5f26072) is in the
  editor's table helper (`markdownTable.js`), which the renderer does not use. So both export forms keep their reason
  at 3.8.1: the diagram block around a Mermaid fence, and the separator line between adjacent tables
  ([Verifying the rendered pages](#verifying-the-rendered-pages)). Recheck them at the next upgrade the same way: the renderer's
  source and dependencies first, then a page published without the form and `make wiki-verify`.
- **Security fixes** in 3.6.0–3.8.1 (history view sanitizing, websocket origin, TOTP reuse, iconify sizes,
  per-page review permission, comment permissions) are the main reason to take the upgrade.

**What a rollback can and cannot do.** Reverting the merge commit returns Argo CD to the 3.5.0 chart and image, but
not the database: the seven migrations stay applied, 3.5.0 has never run against that schema, and the folder rows the
last migration deleted do not come back. The supported rollback is therefore the database dump taken just before,
restored with 3.5.0. pgBackRest's point-in-time recovery restores the whole cluster, every application with it, so it
is not the tool for one application. Pages lose nothing in either case: they come from Git, and `make wiki-sync`
imports the branch again. The settings, accounts, sign-in methods and menus are what the dump protects.

**Before merging (the lead):**

1. A dump of the database `wiki` alone, on a database host as `postgres` (the workstation is not an allowed client,
   see the [Plane guide](/docs/guides/plane)): `pg_dump -Fc wiki > wiki-<date>-3.5.0.dump`, kept until the checks below pass.
   Restore if needed: scale the Deployment to 0, `pg_restore --clean --if-exists -d wiki`, revert the merge, sync.
2. `scripts/secrets.py run /wiki -- make wiki-verify` on 3.5.0, so that any difference after the upgrade is the
   upgrade's.

**After Argo CD has reconciled (the lead):**

1. **Version:** the pod runs the new digest
   (`kubectl --context doku-lab -n wiki get pods -o jsonpath='{..imageID}'` ends with the digest in
   `values.yaml`), the label `app.kubernetes.io/version` is the new tag, and the log shows the
   migrations applied with no error.
2. **Login:** the local administrator signs in, and an Authentik account signs in through OIDC.
3. **Publication:** `scripts/secrets.py run /wiki -- make wiki-sync`, then `make wiki-status` reports the export's
   page count and the Git target healthy.
4. **Pages:** `scripts/secrets.py run /wiki -- make wiki-verify` shows 0 differences (a difference that 3.5.0 did not
   show is the upgrade's: read it before keeping the version).
5. The metrics scrape still answers (`wiki_pages_total` in Prometheus), and the freshness check's next run passes.

## The Wiki tab of each repository

[`services/forgejo/external-wiki.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/forgejo/external-wiki.yaml) declares each repository's Wiki
tab. homelab-iac's is an external link to the portal's home page. The six SDK and configuration repositories have
**no Wiki tab** for now (`wiki: off`, the lead's decision in the review of TASK-111): they are public, the portal
answers on the LAN only, and a tab pointing public readers at a host they cannot reach waits until TASK-110 has
made their READMEs sufficient by themselves and the operator has decided; their built-in wikis are empty, so
nothing is lost. The portal still publishes them (`repositories/<name>`), and `wiki: external` with that page is
the switch once decided. [`scripts/forgejo-external-wiki.py`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/scripts/forgejo-external-wiki.py) applies it
through Forgejo's API (`PATCH /api/v1/repos/{owner}/{repo}` with `has_wiki` and `external_wiki.external_wiki_url`):

- `make forgejo-external-wiki-plan` reads each repository (anonymously when `FORGEJO_TOKEN` is not set) and prints
  what would change; exit 2 when something would.
- `make forgejo-external-wiki-apply FORGEJO_EXTERNAL_WIKI_APPROVED=yes` with `FORGEJO_TOKEN` (administration of the
  repositories) in the environment: one PATCH per repository that differs, read back after each.
- Before it switches a repository away from its built-in wiki, it lists that wiki's pages: when one was last written
  by anyone but the generators the file names (the harness's publication), the repository is left alone and the
  page named for reconciliation. It never deletes a page, a wiki or any other setting.

Inventory of 2026-12-07 (read anonymously): homelab-iac's built-in wiki holds 236 pages, all generated (160
commits: 159 by `harness-wiki`, one by Forgejo's own account when the harness created the first page; 233 pages from
a document of `docs/`, `milestones/` or `tasks/` at `8d659dd`, plus `_Sidebar`, `_Footer` and `All pages`); nothing
to preserve. The six SDK repositories' built-in wikis are empty. The link discloses nothing: the portal answers on the
LAN only. A reader elsewhere reads the repository's README, which must stand on its own (`tests/forgejo-external-wiki.py`
checks homelab-iac's).

## Live checklist: one exporter and the Wiki tabs (TASK-111)

The checklist as it ran before the cutover; its Plane steps name tools removed with Plane (TASK-126).

Before the merge: check in Windmill that the schedule `f/plane/reconcile_every_15min` is still disabled (it is
committed disabled): a scheduled reconciliation would write the changed Plane descriptions of step 3 on its own.

The lead, in this order, after the change is on `main`:

1. **Export.** The push to `main` runs "Wiki publication" with the one export step. Expect in its log
   `wiki-export: … files pushed to the branch wiki (export of <main>)` and no Forgejo-wiki step. Then
   `scripts/secrets.py run /wiki -- make wiki-status` reports the export's page count (147 for this commit, plus
   what later commits add) after the next pull (5 minutes); the removed pages (tasks, milestones, `agents`, the
   knowledge map, the dashboard) answer "page not found". Rollback: revert the commit; the next export brings the
   pages back (the wiki applies the diff).
2. **Freshness check, right after the merge.** The deployed script still downloads main's exporter and calls its
   `--freshness`, which this change removes: from the merge until this push every run fails, and after three
   failed runs (about 45 minutes) `AutomationJobFailing` fires; that alert is expected if this step is late, and
   clears with the next good run. `scripts/secrets.py run /windmill -- make windmill-push`: expect
   `f/wiki/freshness: updated (<hash>)`. Wait a minute, then
   `scripts/secrets.py run /windmill -- .venv/bin/python scripts/windmill-admin.py run f/wiki/freshness`: expect
   `"current": true` and `"pages": 147` (or the newer count). The schedule stays enabled. Rollback: push the previous
   version of `windmill/f/wiki/freshness.py` the same way.
3. **Plane descriptions.**
   The task records' Wiki.js links leave every description plane-sync renders (task records are no longer pages), so
   every description plane-sync wrote before no longer equals Git's rendering. Run, in this order, before anything
   reads plane-sync's report (the OpenProject migration's plan does): `make plane-sync-plan`. Expect one description
   update per synced task and nothing else: its last stderr line `plane-sync: dry-run (git): <N> operation(s), <D>
   drift, 0 conflict(s), 0 failed, 0 description(s) refused …` with N the number of synced tasks, and every operation
   of the report a description update: `jq '[.operations[] | select(.op != "update_work_item" or (.changes | keys)
   != ["description"])] | length' .local/plane-sync/report.json` prints 0 (doku-plane's `update_work_item` names its
   fields in `changes`).
   **Expected drift:** D may be above 0. doku-plane reports a drift of kind `restored` for every update of a work item
   that another account than the sync's (a person, the broker) updated last, naming the fields the update restores;
   here those are `["description"]` only. `jq '[.drift[] | select(.kind != "restored" or .fields != ["description"])]
   | length' .local/plane-sync/report.json` prints 0.
   **Not expected, stop and look:** any other operation (a create, a state, a label, a module), any drift of another
   kind or naming another field, any conflict or failure. That is a change of the records or of Plane, not of this
   merge. Otherwise: `make plane-sync-apply PLANE_SYNC_APPROVED=yes` once (it reads `/plane` and `/windmill` itself
   and refuses while the schedule is enabled), then the final `make plane-export`, then `make plane-sync-plan` again:
   `0 operation(s), 0 drift`. Only then the OpenProject migration's plan (docs/guides/openproject-migration.md, "The
   real run"); before this, it flags every one of these descriptions as a conflict.
4. **Plan the Wiki tabs.** `make forgejo-external-wiki-plan`: expect seven lines, homelab-iac's
   `Homelab/homelab-iac: built-in wiki -> external https://wiki.doku-lab.net/ (built-in wiki: 236 page(s), 236 generated)`
   and six `<repository>: built-in wiki -> no Wiki tab (built-in wiki: 0 page(s), 0 generated)` (more if the old publication ran again meanwhile, still all
   generated), and exit 2. Any line `left alone` names a page to reconcile first: move its content into `docs/` or
   record that it is not needed, then plan again.
5. **Apply.** With a token of an account that administers the seven repositories (entered at the keyboard, never
   stored in the repository): `FORGEJO_TOKEN=… make forgejo-external-wiki-apply FORGEJO_EXTERNAL_WIKI_APPROVED=yes`.
   Expect seven lines ending `(read back)`, exit 0; `make forgejo-external-wiki-plan` then prints seven `unchanged`
   lines, exit 0. In a browser: homelab-iac's Wiki tab opens the portal, the SDK repositories show none;
   `https://git.doku-lab.net/Homelab/homelab-iac/wiki` no longer shows the generated pages.
   Rollback: set `wiki: builtin` for a repository in the file and apply again (the built-in wiki and its pages are
   still in `<repository>.wiki.git`), or Settings → Units → Wiki in Forgejo.
6. **Record** in TASK-111: the export's page count from `make wiki-status`, the freshness run's JSON, the plan
   before and after.

## Live steps after a change of this chain

In this order: the alert rules only after the metrics endpoint is on (otherwise `WikiMetricsMissing` fires after 30
minutes), and the freshness schedule right after an export (otherwise the first runs report a branch behind).

```
# 1. the wiki's metrics endpoint (configure changes only what differs)
scripts/secrets.py run /wiki /authentik -- make wiki-configure WIKI_CONFIGURE_APPROVED=yes
# 2. the scrape (services/observability/cluster.alloy) reaches the cluster through Argo CD's `monitoring` application;
#    the rules (alerts.yml) through the observability VM:
scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes
# 3. the freshness check: make windmill-push (publishes the check's code from this commit), one manual run of
#    f/wiki/freshness, then enabled: true in windmill/f/wiki/freshness_every_15min.schedule.yaml and make windmill-push again
scripts/secrets.py run /windmill -- make windmill-push
# 4. the wiki holds what the export published, and its pages read as exported
scripts/secrets.py run /wiki -- make wiki-status
scripts/secrets.py run /wiki -- make wiki-verify
# 4b. what a reader's browser shows: the negative control first (it must FAIL on not-found), then the pages
scripts/secrets.py run /wiki -- make wiki-browser-check WIKI_BROWSER_PAGES=zz-no-such-page
scripts/secrets.py run /wiki -- make wiki-browser-check
```

5. Before the schedule is enabled, the manual run of `f/wiki/freshness` must print `"current": true` (after an
   export). Wait a minute after `make windmill-push` before that run: Windmill resolves a new version's requirements
   in a job of its own, and a run started before it ends still executes the previous version (seen on 2026-12-05:
   the traceback's line numbers were the old file's). A `# requirements:` header replaces what Windmill infers from
   the imports, so the header lists Windmill's own client (`wmill`, at the server's version; `tests/wiki.py`); the
   check needs nothing else but `git` in the worker image. With the schedule on and `git` missing,
   `AutomationJobFailing` fires.
6. From the LAN, none of these answers metrics (expect 404, never a `wiki_` line), while `up{job="wiki"}` in
   VictoriaMetrics is 1:
   `for p in /metrics /metrics/ //metrics /Metrics; do curl -s https://wiki.doku-lab.net$p | grep -c '^wiki_'; done`
   (each prints 0). The route excludes them with ``!PathRegexp(`(?i)^/+metrics/?$`)``: Traefik v3 rule syntax, Go
   regexp, `(?i)` for any case, anchored by `^`/`$` \[verified: Traefik reference "Rules and priority", v3 docs\]. That
   the k3s release here (`v1.35.8+k3s1`) bundles Traefik v3 is \[unverified\]: the probes are the check.
7. Administration → Security (or the site's editor settings): HTML sanitization is on, so raw HTML from an SDK
   README cannot run script in a reader's session. Record the setting in the task.
8. Forgejo: the release tags of the published repositories are protected (Settings → Tags), so a tag cannot be
   moved by a push. The pinned commit in the registry stops an export from a moved tag either way.
