---
id: TASK-088
title: "Wiki.js as the DokuLab documentation portal: domain navigation, provenance, several repositories, publication checks"
summary: The existing one-way publication (CI export, branch wiki, pull-only Git storage) gains domain navigation, source revision on every page, pages from the SDK repositories, failure detection and a backup requirement
type: task
status: planned
priority: medium
milestone: M017
created: 2026-12-05
updated: 2026-12-05
tags: []
depends_on: [TASK-029]
related: [TASK-035, TASK-070, TASK-087]
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence: []
program:
  repo: homelab-iac
  stage: planned
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-04: ADR-021 standing authorization; operator directive of 2026-12-05'
  workstream: Engineering Platform
---

<!--
Task: the operational unit that guides an agent through one implementation step.
Create when: work spans a session boundary or needs explicit verification evidence.
Status vocabulary: planned | in-progress | blocked | completed | cancelled.
Rules:
- Never mark completed without evidence (command output, test result, commit).
- If a command failed, record the failure. If nothing was verified, write "not verified".
- Keep summaries proportional: a small task needs two factual sentences, not a log.
- A feature or fix ships with its tests in the project's test framework, written in this task and listed in
  `related_tests`. If no test is possible, say why in `tests_justification`; `harness check` refuses a completed
  task that has implementation paths but neither.
-->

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

Relevant documents, prior decisions and existing implementations to reuse:

-

## Acceptance criteria

- [ ]

## Verification

Commands that prove the criteria (also listed in `verification_commands`):

```
```

## Tests

Tests added or updated for this change (paths also listed in `related_tests`):

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

_Not completed._
