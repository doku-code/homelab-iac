---
id: TASK-088
title: 'Wiki.js as the DokuLab documentation portal: domain navigation, provenance, several repositories, publication checks'
summary: The one-way publication to Wiki.js gains a portal home, domain pages, provenance, SDK repositories, freshness alerts and a backup requirement
type: task
status: in-progress
priority: medium
milestone: M017
created: 2026-12-05
updated: 2026-12-07
tags:
- wiki
- documentation
depends_on:
- TASK-029
related:
- TASK-035
- TASK-070
- TASK-087
- GUIDE-wiki
- REF-wiki-js-3-5-git-storage-navigation-and-metrics
- ARCH-dokulab-program
related_decisions:
- ADR-017
- ADR-022
related_implementations:
- scripts/wiki-export.py
- scripts/wiki-admin.py
- windmill/f/wiki/freshness.py
- services/observability/alerts.yml
- services/observability/cluster.alloy
related_tests:
- tests/wiki.py
- tests/observability.py
- tests/windmill-k3s.py
- tests/plane-orchestration.py
- tests/windmill-k3s.py
tests_justification: ''
verification_commands:
- .venv/bin/python tests/wiki.py
- .venv/bin/python tests/observability.py
- .venv/bin/python tests/windmill-k3s.py
- .venv/bin/python tests/plane-orchestration.py
evidence:
- 2026-12-05 tests/wiki.py PASS (export of this repository and of made-up repositories; see Evidence)
- '2026-12-05 merged to main through the merge gate after two review rounds (review-088: merge now, five follow-ups done): domains, provenance, pinned SDK releases, freshness check, alerts; never run make wiki-publish from a commit that is not on main'
- '2026-12-05 live (lead): wiki-status before: 236 pages, the same as the export of 5da454524fc5, metrics endpoint off; wiki-configure: ''metrics: updated includeRuntime, includeWiki, isEnabled'', ''sign-in: Authentik updated'', ''storage: Synced; 236 pages''; afterwards ''metrics endpoint: on at /metrics'''
- '2026-12-05 the four probes through the public route (/metrics, /metrics/, //metrics, /Metrics): HTTP 404 each, no wiki_ line; up{job="wiki"} is 1 in VictoriaMetrics; Argo CD applications wiki and monitoring Synced and Healthy'
- 2026-12-05 14:14 UTC observability-configure applied (alert rules, log alerts, Loki ruler); PBSDown alone silenced in Alertmanager for 14 days because PBS is not installed yet (to delete at step 9 of the PBS guide)
- '2026-12-05 windmill-push created f/wiki/freshness and its schedule (disabled); the first manual run FAILED with ''ModuleNotFoundError: No module named wmill'': a requirements header replaces what Windmill infers from the imports, its own client included. Fixed by listing wmill at the server''s version in both scheduled scripts, with a test that every third-party import is listed and pinned (tests/windmill-k3s.py); f/plane/reconcile had the same defect, found before its first run'
- '2026-12-05 after the requirements fix on main (wmill at the server version in both scheduled scripts, asserted by tests/wiki.py and tests/plane-orchestration.py): windmill-push updated both scripts; a run started at once still executed the previous version (Windmill resolves a new version dependencies in a job of its own); a minute later f/wiki/freshness returned current true for main 2918df187e03, 238 pages, 0 pending commits; the schedule is enabled in this change'
- '2026-12-05 read-only: the four published repositories each have a tag protection v* limited to doku-code; Wiki.js 3.5.0 has no sanitization switch in its security settings and the Markdown editor has allowHTML true: whether rendered raw HTML is sanitized is not verified'
- '2026-12-05 step 7 (read-only, in the running image wiki-backend 3.5.0): the server sanitizes every stored render with sanitize-html 2.18.1 (backend/models/rendering.ts, backend/helpers/sanitizeRender.ts): no script element, no inline handler, no javascript: URL; an iframe needs the write:scripts permission, a style element its own permission. There is no switch to turn it off (which is why the security settings show none); allowHTML only decides whether Markdown''s raw HTML is parsed at all. Not exercised with a marker page (a page created by hand would enter the Git storage''s history); that an imported page passes the same sanitizer at its first render is read from the comment on storeRerender, not traced further.'
- '2026-12-05: the freshness schedule is enabled in the repository after a manual run returned current for main 2918df187e03 with 238 pages; a run started right after windmill-push fails until Windmill''s dependency job has finished (about a minute; guide step 5).'
- '2026-12-07: records pass (TASK-114): ''windmill-push after this merge'' removed from the first blocker: done on 2026-12-05 (the two 2026-12-05 lines: windmill-push, freshness current, schedule enabled); worker fields cleared (stopped, merged)'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers:
  - 'live: rendering test of raw HTML on a sandbox page (or allowHTML off if the pages render the same); deletion exercise'
  - 'operator: read access stays administrators only unless opened'
  authorization: 'granted 2026-12-04: ADR-021 standing authorization; operator directive of 2026-12-05'
  workstream: Engineering Platform
---

# Wiki.js as the DokuLab documentation portal: domain navigation, provenance, several repositories, publication checks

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

- [Portal guide](../docs/guides/wiki.md) (authoritative for how the chain works now); Wiki.js 3.5.0 behaviour read from
  its source: [REF-wiki-js-3-5-git-storage-navigation-and-metrics](../docs/reference/external/wiki-js-3-5-git-storage-navigation-and-metrics.md).
- Multi-repository evaluation: [DokuLab engineering program, "Documentation portal"](../docs/architecture/dokulab-program.md#documentation-portal).
- Built on TASK-029 (deployment, export, configuration tool) and TASK-035 (maps, Forgejo wiki).

## What was done (2026-12-05, worker, offline)

How the portal works (publication, domains, provenance, removed pages, SDK repositories, alerts, access, backup,
live steps) is in the [guide](../docs/guides/wiki.md); the evaluation of several repositories is in the
[architecture document](../docs/architecture/dokulab-program.md#documentation-portal). Only what neither says:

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
