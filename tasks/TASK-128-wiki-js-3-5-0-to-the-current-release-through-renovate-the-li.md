---
id: TASK-128
title: "Wiki.js 3.5.0 to the current release through Renovate: the lifecycle's first end-to-end proof"
summary: "Renovate sees chart 3.5.0 to 3.8.1 but holds it under 'Pending Status Checks', and values.yaml pins image.tag without a repository so the image would stay behind: fix the declaration, let Renovate open the PR, review, merge, reconcile, verify live"
type: task
status: in-progress
priority: high
milestone: M017
created: 2026-12-08
updated: 2026-12-08
tags: []
depends_on: []
related:
- TASK-111
- TASK-029
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ""
verification_commands: []
evidence:
- '2026-12-08 01:05Z (lead, read-only): live pod ghcr.io/requarks/wiki:3.5.0 (digest 3de04952…); Renovate 45.14.1 lists the chart 3.5.0 → 3.8.1 under ''Pending Status Checks'' (issue 2) and no Wiki.js image: values.yaml pinned image.tag without a repository, so a chart bump alone would have left the image behind; the preset''s Monday window and three days of release age explain why no pull request exists. 01:33Z worker/task-128-wiki-renovate e623adf1 (task-110-toolkit, Opus 5.5 medium; lead read the diff): image pinned by repository, tag and the live digest; a regex manager for that file moves tag and digest together, helm-values off for the file, chart and image grouped in one pull request; tests/renovate.py and tests/wiki.py (versions equal, extractable); fixtures for checklists and images; guide section ''Upgrading Wiki.js'' (seven migrations, none reversible: a pg_dump of the wiki database before the merge is the rollback; no configuration change; the exporter''s Mermaid and table workarounds keep their reason on 3.8.1). The worker''s local Renovate dry run produced exactly one branch for both. NOT yet: landed, Renovate''s pull request, the upgrade, live verification.'
- '2026-12-08 03:15Z-03:31Z (lead), LIVE, the lifecycle on Wiki.js: with the manager and group on main (da20cf15), an extra run of the deployed Renovate job (renovate-lead-12080315) rewrote the dashboard: one item ''update wiki.js chart and image to v3.8.1'' naming chart and image, under Pending Status Checks; its box ticked by the lead; the next run (renovate-lead-12080317) opened pull request 7, branch renovate/wiki.js-chart-and-image 197d16d5, changing exactly three values: the chart''s targetRevision, the image tag and the image digest sha256:6cca7e54…dc674 (the digest the dry run had found). Its status renovate/stability-days stays pending although upstream published 3.8.1 on 2026-12-04T23:46:53Z, more than three days before (read on the upstream release list; 3.8.1 is the latest release): Renovate has no release date for this registry without a github.com token (a coverage defect for TASK-130, not a reason to wait). Before merging, as the guide says: pg_dump -Fc of the database wiki on the primary pg-03 (/var/lib/postgresql/wiki-20261208-3.5.0.dump, 10460112 bytes, mode 0600 postgres, 58 table-data entries listed by pg_restore -l, kept until the checks pass); make wiki-verify on 3.5.0 at da20cf15: 154 pages, no difference; the pod runs the digest 3de04952…e5b6. The branch merged into the candidate as it is; tests/wiki.py and tests/renovate.py pass on the merge.'
- '2026-12-08 04:02Z to 04:11Z (lead), the upgrade deployed and verified live: main 0b828fa1 (gate pass, 76 steps, 1871 s; Forgejo CI success on Validate, Documentation validation and Wiki publication) carries Renovate''s pull request 7 unchanged (chart 3.8.1, image tag 3.8.1 with digest sha256:6cca7e54…dc674). Argo CD application wiki Synced and Healthy on that commit; the new pod started 04:07:55Z and reports ''Wiki.js 3.8.1'', ''Ensuring DB migrations have been applied'' followed by ''Settings merged with DB successfully'', both sign-in strategies enabled (Local Authentication, Authentik), restarts 0, image ID the pinned digest. After it: front page and sign-in page 200 through the edge, make wiki-status (Git storage enabled and healthy, both sign-in strategies on, metrics endpoint on), make wiki-sync (156 pages), make wiki-verify (export of 0b828fa1: 156 pages, stored source and stored render: no difference; output .local/reviews/wiki-verify-20261208-0410-after-upgrade.out), wiki_pages_total 156 in VictoriaMetrics. Renovate''s next run (04:10Z) closed pull request 7 by itself (its commit is in main; Forgejo refuses the manually-merged mark for this repository, so the pull request shows closed, not merged) and the dashboard lists both dependencies at 3.8.1 with the digest. Not verified: a browser-rendered page and a human sign-in through Authentik after the upgrade (operator). The database dump of 3.5.0 stays on pg-03 (/var/lib/postgresql/wiki-20261208-3.5.0.dump) for a few days as the rollback. Release age was checked by the lead on the upstream release list (published 2026-12-04T23:46Z) because Renovate''s renovate/stability-days status stays pending without a github.com token (gap recorded in TASK-130).'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-08: the directive N of the operator (engineering integration, platform polish and software lifecycle), saved under .local/reviews/directives; approval boundaries unchanged except the decommissioning of Plane within its stated prerequisites'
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

# Wiki.js 3.5.0 to the current release through Renovate: the lifecycle's first end-to-end proof

## Goal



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
