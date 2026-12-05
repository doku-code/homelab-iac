---
id: TASK-088
title: "Wiki.js as the DokuLab documentation portal: domain navigation, provenance, several repositories, publication checks"
summary: The one-way publication to Wiki.js gains a portal home, domain pages, provenance, SDK repositories, freshness alerts and a backup requirement
type: task
status: in-progress
priority: medium
milestone: M017
created: 2026-12-05
updated: 2026-12-05
tags: [wiki, documentation]
depends_on: [TASK-029]
related: [TASK-035, TASK-070, TASK-087, GUIDE-wiki, REF-wiki-js-3-5-git-storage-navigation-and-metrics, ARCH-dokulab-program]
related_decisions: [ADR-017, ADR-022]
related_implementations: [scripts/wiki-export.py, scripts/wiki-admin.py, windmill/f/wiki/freshness.py, services/observability/alerts.yml, services/observability/cluster.alloy]
related_tests: [tests/wiki.py, tests/observability.py, tests/windmill-k3s.py, tests/plane-orchestration.py]
tests_justification: ""
verification_commands:
  - .venv/bin/python tests/wiki.py
  - .venv/bin/python tests/observability.py
  - .venv/bin/python tests/windmill-k3s.py
  - .venv/bin/python tests/plane-orchestration.py
evidence:
  - "2026-12-05 tests/wiki.py PASS (export of this repository and of made-up repositories; see Evidence)"
program:
  repo: homelab-iac
  stage: review
  agent: task-088-wiki-portal (claude-worker, claude-opus-5-5, medium); lead runs the live steps
  workspace: /srv/agent-work/task-088-wiki-portal
  branch: task/task-088-wiki-portal
  pr: ''
  ci: none
  artifacts: []
  blockers: [live steps of the lead (wiki-configure, observability-configure, windmill-push, wiki-status) and the two live exercises of the acceptance criteria]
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

1. **Domain navigation**: the export writes the portal home (the wiki's home page, `README.md` of the tree), `domains`
   and one `domains/<slug>` per domain that has documents (16 today). Membership comes from each document's
   `tags`, `topics` and `type` (`DOMAINS` in `scripts/wiki-export.py`: a vocabulary of terms, not a list of documents).
   The maps of `docs/hubs` are listed on the home page and under their subject. The sidebar of Wiki.js 3.5 is
   database state: with the navigation automations a 3.x site has on by default (`includeStorageOperations`
   included), the imported `domains` page and folder reach the menus with no admin call. If the live site has them
   off: Administration → Navigation → Automations, or a `Domains` link in the site-wide menu (guide, "Navigation").
2. **Provenance**: every repository page states repository, the commit that last gave the file its content
   (`src/commit/<sha>/<path>`, as `git log -1` says), the path and the branch or tag link. The front matter's
   relations are links. The home page names the export's commit.
3. **Removed and renamed pages**: verified in the 3.5.0 source. A pull applies `git diff --name-status -M` from the
   commit last agreed: D deletes the page, R moves it, a rename git does not see is D plus A. A force push or another
   branch makes the next pull apply nothing, and `importAll` never deletes. The export pushes one commit on top,
   never forced (tested). The repository README moves to `repositories/homelab-iac`; the home page becomes the
   portal.
4. **Failure detection**, no new credential: `wiki-export.py --freshness` compares `.wiki-export.json` on the branch
   with main's newest change to what the export reads. `windmill/f/wiki/freshness` (committed disabled) pushes
   `homelab_job_*{job="wiki-publication"}`, so the existing `AutomationJobStale` and `AutomationJobFailing` fire, and
   `homelab_wiki_export_pages`. The wiki's own metrics endpoint (turned on by `wiki-admin.py configure`, anonymous from
   private addresses) is scraped by Alloy in the cluster. New rules: `WikiPagesNotPulled` (page counts differ for 30
   minutes) and `WikiSchedulerStopped`.
5. **Read access**: LAN and cluster only; Wiki.js 3.5 denies guests by default and nothing here changes groups, so
   only signed-in users read: the local administrator and `homelab-admins` through Authentik, all administrators.
   Everything exported is already in the public repository (and its GitHub mirror). If the portal were opened, the
   new exposure is the aggregation: addresses and guest layout (inventory, network map, investigations),
   procedures, agent instructions. Rule: tracked files only, `visibility: private` left out, credential-shaped text
   stops the export (tested). Who may read is unchanged; that is the operator's choice.
6. **Several repositories**: implemented by extending the export: public registry entries with a release tag are
   cloned at the tag, anonymously, and published under `repositories/<name>/` with provenance. Today: 4 repositories,
   12 documents. Evaluation and the alternatives: architecture document.
7. **Tasks**: stay published as the Git record (goal, scope, evidence), read-only; the index is titled "Tasks
   (historical record)" and says Plane owns the work state (ADR-022, TASK-087). Recommendation for ADR-022 (owned
   by the Plane worker, not edited here): "The wiki publishes `tasks/` read-only as the Git record of each task; it
   shows no work state and is never an input to Plane or to the reconciliation. Plane is not published to the wiki."
8. **Backup requirement** recorded in TASK-070 and the guide: database `wiki` (covered by the PostgreSQL backup),
   configuration in Git plus Phase `/wiki`, no volume and no uploaded assets. Nothing needs the wiki to recover:
   every page is generated from Git, the deployment has no volume, and no Make target, role or root reads it.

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
(expect `metrics: updated …`), `scripts/secrets.py run / /monitoring /postgresql /authentik -- make observability-configure
OBSERVABILITY_CONFIGURE_APPROVED=yes`, `scripts/secrets.py run /windmill -- make windmill-push`, one manual run of
`f/wiki/freshness` (expect `"current": true`), then enable its schedule; after the first export of this change,
`scripts/secrets.py run /wiki -- make wiki-status` (expect the page count "the same" as the export, `metrics endpoint: on at /metrics`).
Exercises: delete a scratch document on `main` and confirm its page answers "not found" after the next pull; for the
alert, a freshness run against a main ahead of the branch (or the workflow disabled for 30 minutes) must raise
`AutomationJobStale` for `wiki-publication`.

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| tests/wiki.py | export: portal, domains, provenance, related links, links; privacy and credential rule; removal and rename between exports; freshness; registry and SDK repositories; Windmill metrics; metrics configuration | `.venv/bin/python tests/wiki.py` | PASS 2026-12-05 |
| tests/observability.py | wiki scrape keep-list, wiki alerts ask only for kept series | `.venv/bin/python tests/observability.py` | PASS 2026-12-05 |
| tests/windmill-k3s.py | the new script and schedule are published; no token in it | `.venv/bin/python tests/windmill-k3s.py` | PASS 2026-12-05 |
| tests/plane-orchestration.py | Plane schedule found among several | `.venv/bin/python tests/plane-orchestration.py` | PASS 2026-12-05 |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Export of this repository with the SDK repositories (network to git.doku-lab.net, anonymous) | 223 pages; 16 domains; 4 repositories (doku-netbox-sdk v0.2.1, renovate-config v1.0.0, doku-tofu-modules v1.0.0, doku-ansible-collection v0.1.0) | `scripts/wiki-export.py --out` | 2026-12-05 |
| tests/wiki.py, tests/observability.py, tests/windmill-k3s.py, tests/plane-orchestration.py | PASS | worker branch | 2026-12-05 |
| Wiki.js 3.5.0 Git storage, navigation, guests, metrics | read in the source of the tag | REF-wiki-js-3-5-git-storage-navigation-and-metrics | 2026-12-05 |
| Live wiki (sidebar, page count, guest access, alerts) | not verified (no access from the worker) | | |

## Completion summary

_Not completed: the live steps and the two live exercises above are the lead's._
