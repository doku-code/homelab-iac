---
title: 'TASK-088 — Wiki.js as the DokuLab documentation portal: domain navigation, provenance, several repositories, publication checks'
description: The one-way publication to Wiki.js gains a portal home, domain pages, provenance, SDK repositories, freshness alerts and a backup requirement
published: true
tags:
- task
- in-progress
- wiki
- documentation
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-088 — Wiki.js as the DokuLab documentation portal: domain navigation, provenance, several repositories, publication checks

> **ID:** TASK-088 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [5d2edc25abf4](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/5d2edc25abf447ea1acba1ecb06d0010a45f7f85/tasks/TASK-088-wiki-js-as-the-dokulab-documentation-portal-domain-navigatio.md) · `tasks/TASK-088-wiki-js-as-the-dokulab-documentation-portal-domain-navigatio.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-088-wiki-js-as-the-dokulab-documentation-portal-domain-navigatio.md)
>
> **Related:** [TASK-035 — Documentation maps: hub pages generated from the repository and a wiki with a curated sidebar](/tasks/task-035-documentation-maps-hub-pages-generated-from-the-repository-a) · [TASK-070 — Backup and recovery integration: PostgreSQL, Plane, Forgejo, Phase, Authentik, Vaultwarden, NetBox, state](/tasks/task-070-backup-and-recovery-integration-postgresql-plane-forgejo-pha) · [TASK-087 — Self-contained Plane work items and the documentation ownership model (Plane, Git and Forgejo, Wiki.js)](/tasks/task-087-self-contained-plane-work-items-and-the-documentation-owners) · [Wiki.js documentation portal](/docs/guides/wiki) · [Wiki.js 3.5: Git storage pull, navigation menus, guest access and the metrics endpoint](/docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics) · [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [TASK-029 — Wiki.js 3 on k3s showing this repository's documentation](/tasks/task-029-wiki-js-3-on-k3s-showing-this-repository-s-documentation)

## Goal

Wiki.js becomes the human-readable documentation portal of the whole DokuLab ecosystem, published from Git through
the mechanism that already exists (operator, 2026-12-05). Nothing is redeployed and no second synchronization is
introduced.

## What exists (inspected read-only on 2026-12-05)

- Wiki.js 3.5.0 on k3s under Argo CD (`services/wiki`), one replica, shared PostgreSQL, LAN only, sign-in through
  Authentik beside the local administrator; pod ready, 5 restarts since deployment.
- One-way publication: a push to `main` touching documentation runs `.forgejo/workflows/harness-wiki-publish.yml`,
  `scripts/wiki-export.py` writes the page tree and pushes it as one commit to the branch `wiki` of homelab-iac, and
  the wiki's Git storage pulls that branch every five minutes (pull-only: the wiki cannot write to Git).
- Published: README, AGENTS, `docs/` without the archive, `milestones/`, `tasks/`, `history/`: 191 pages; the branch
  head is the export of the current `main` (`docs: export of 33084aa8…`), so the wiki reflects the current revision.
- Only homelab-iac contributes. Navigation follows the folders (one index page per folder) plus the generated maps
  of `docs/hubs` (TASK-035). Each page has a line with status, type, dates and a link to the source file on `main`
  (a branch link, not a commit). Links between documents are rewritten and checked by `tests/wiki.py`.

Not established yet, to verify in this task: whether a page removed or renamed in Git disappears from the wiki at
the next pull; who can read the wiki without signing in; how a failed export or a failed pull would be noticed
(today: the workflow's status and `make wiki-status`, no alert); whether tasks belong in the portal once Plane owns
them.

## Scope

- Navigation by operational domain, adapted to the documents that exist (infrastructure architecture, Proxmox hosts
  and cluster, networking and DNS, TrueNAS and storage, Kubernetes and GitOps, platform services, databases and data
  services, Garage, PBS and recovery, Forgejo and CI/CD, Plane and orchestration, SDK catalog and interfaces,
  procedures, troubleshooting, security and access, decisions and contracts); no empty section, no page generated
  for its own sake; the knowledge graph relationships kept.
- Provenance on every page: source repository, commit and path.
- Several repositories: evaluate the smallest extension so that each SDK repository's own documentation (from its
  released version, per the repository registry) is published with its provenance; each repository stays the owner
  of its documentation; a dedicated publication repository only if the wiki's single Git storage requires it.
- Publication stays reproducible and idempotent through CI, with links and rendering verified; removed and renamed
  pages handled; failures detected by an alert through the existing route.
- Nothing sensitive published: private inventory, credentials and operational details stay out; state who can read
  the portal.
- The wiki never writes to Git; an editing workflow from the wiki would need its own reviewed decision.
- Backup requirement recorded for TASK-070: the wiki's database, configuration and uploaded assets; the wiki is not
  needed to recover the infrastructure that hosts it.

## Acceptance criteria

- [ ] Domain navigation live, every entry leading to an existing page; no broken internal link (checked by a test)
- [ ] Every page shows repository, commit and path of its source
- [ ] At least one SDK repository's documentation published from its release with provenance, or the evaluation
      says precisely why not yet
- [ ] A removed source page disappears from the portal; a failed publication raises an alert (both exercised)
- [ ] Read access and the sensitive-content rule verified and documented


## Context

- [Portal guide](/docs/guides/wiki) (authoritative for how the chain works now); Wiki.js 3.5.0 behaviour read from
  its source: [REF-wiki-js-3-5-git-storage-navigation-and-metrics](/docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics).
- Multi-repository evaluation: [DokuLab engineering program, "Documentation portal"](/docs/architecture/dokulab-program#documentation-portal).
- Built on TASK-029 (deployment, export, configuration tool) and TASK-035 (maps, Forgejo wiki).

## What was done (2026-12-05, worker, offline)

How the portal works (publication, domains, provenance, removed pages, SDK repositories, alerts, access, backup,
live steps) is in the [guide](/docs/guides/wiki); the evaluation of several repositories is in the
[architecture document](/docs/architecture/dokulab-program#documentation-portal). Only what neither says:

- **Tasks in the portal**: recommendation for ADR-022 (owned by the Plane worker, not edited here): "The wiki
  publishes `tasks/` read-only as the Git record of each task; it shows no work state and is never an input to Plane
  or to the reconciliation. Plane is not published to the wiki."
- **Review round 1 (review-088)**, all ten findings fixed with tests: regular files only (links, submodules,
  oversized and binary documents left out) and the token given to `git push` only (1); the first time a pending
  commit was seen, kept in the Windmill state, with the first-parent line as fallback (2); no export over a newer
  one, a refused push checked again (3); the metrics settings written whole, the fake refusing a partial object (4);
  `PYTHONPATH` passed to the exporter, a full fetch (5); `tests/wiki.py` and an offline export in `validate.yml` (6);
  credential patterns widened, AWS example keys allowed (7); registry tags pinned to their commit, clone timeout and
  size caps (8); `/metrics` out of the route, `WikiPagesNotPulled` for 1h, `WikiMetricsMissing` (9); the registry's
  status column parsed, skipped rows named, decisions and procedures domains link to their index (10).
- **Review round 2 follow-ups**: only a commit on the remote's `main` is published (1); registry pins are full
  40-character commits (2); the first scheduled freshness run counts from now (3); the route excludes exactly
  `/metrics` in any case and with repeated slashes (4); `access_token`-style keys, process-group kill on timeout, and
  helm errors other than identified download failures fail the test (5).
- `tests/observability.py` and `tests/windmill-k3s.py` are not in `validate.yml`: both render charts with `helm`
  and download them, which the CI container does not have. `tests/wiki.py` prints `SKIPPED` for its chart part there.

## Acceptance status (2026-12-05)

- [x] Domain navigation in the export, every entry leading to an existing page; no broken internal link (`tests/wiki.py`). Live sidebar: not verified
- [x] Every page shows repository, commit and path of its source (`tests/wiki.py`)
- [x] SDK repositories' documentation published from their release with provenance (export of 2026-12-05: 4 repositories; live: not verified)
- [ ] A removed source page disappears from the portal; a failed publication raises an alert. Both exercised offline only; live exercise is the lead's
- [x] Read access and the sensitive-content rule documented and the rule tested; live read access not verified

## Verification

```
.venv/bin/python tests/wiki.py
.venv/bin/python tests/observability.py
.venv/bin/python tests/windmill-k3s.py
.venv/bin/python tests/plane-orchestration.py
.venv/bin/python scripts/wiki-export.py --out .local/wiki-export   # with network: the 4 SDK repositories
```

Live (the lead), in order: `scripts/secrets.py run /wiki /authentik -- make wiki-configure WIKI_CONFIGURE_APPROVED=yes`
(expect `metrics: updated …`; the PUT carries the whole object), `scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure
OBSERVABILITY_CONFIGURE_APPROVED=yes`, `scripts/secrets.py run /windmill -- make windmill-push`, one manual run of
`f/wiki/freshness` (expect `"current": true`), then enable its schedule; after the first export of this change,
`scripts/secrets.py run /wiki -- make wiki-status` (expect the page count "the same" as the export, `metrics endpoint: on at /metrics`).
Exercises: delete a scratch document on `main` and confirm its page answers "not found" after the next pull; for the
alert, a freshness run against a main ahead of the branch (or the workflow disabled for 30 minutes) must raise
`AutomationJobStale` for `wiki-publication`.

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| tests/wiki.py | export: portal, domains, provenance, related links, links; regular files only (links, oversized, binary); privacy and credential rule; token only in the push; no forced push; removal and rename between exports; no export over a newer one (both orders, re-run, shallow clone, refused push); freshness on the first-parent line; registry columns, tag pinning, size cap; Windmill first-seen state and child environment; metrics configuration written whole; route without `/metrics` | `.venv/bin/python tests/wiki.py` | PASS 2026-12-05 (round 1; chart part run with helm) |
| tests/observability.py | wiki scrape keep-list, wiki alerts ask only for kept series, `WikiMetricsMissing` on `up` | `.venv/bin/python tests/observability.py` | PASS 2026-12-05 |
| tests/windmill-k3s.py | the new script and schedule are published; no token in it | `.venv/bin/python tests/windmill-k3s.py` | PASS 2026-12-05 |
| tests/plane-orchestration.py | Plane schedule found among several | `.venv/bin/python tests/plane-orchestration.py` | PASS 2026-12-05 |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Export of this repository with the SDK repositories (network to git.doku-lab.net, anonymous) | 223 pages; 16 domains; 4 repositories (doku-netbox-sdk v0.2.1, renovate-config v1.0.0, doku-tofu-modules v1.0.0, doku-ansible-collection v0.1.0) | `scripts/wiki-export.py --out` | 2026-12-05 |
| tests/wiki.py, tests/observability.py, tests/windmill-k3s.py, tests/plane-orchestration.py | PASS | worker branch | 2026-12-05 |
| Wiki.js 3.5.0 Git storage, navigation, guests, metrics | read in the source of the tag | REF-wiki-js-3-5-git-storage-navigation-and-metrics | 2026-12-05 |
| Export after review round 1, registry tags pinned (anonymous, git.doku-lab.net) | 226 files; 4 repositories checked against their pinned commits; doku-secrets-sdk, doku-plane-sdk (no tag) and dokulab-sandbox (not public) named as skipped | `scripts/wiki-export.py --out` | 2026-12-05 |
| Mutation check of the round 1 fixes (each fix reverted alone, tests/wiki.py run) | 13 of 13 reverted fixes make tests/wiki.py fail | worker job directory, not committed | 2026-12-05 |
| Mutation check of the round 2 follow-ups (each reverted alone, tests/wiki.py run) | 9 of 9 reverted changes make tests/wiki.py fail | worker job directory, not committed | 2026-12-05 |
| Live wiki (sidebar, page count, guest access, alerts, HTML sanitization, tag protection) | not verified (no access from the worker) | | |

## Completion summary

_Not completed: the live steps and the two live exercises above are the lead's._
