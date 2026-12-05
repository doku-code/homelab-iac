---
id: TASK-092
title: 'OpenProject on k3s through Argo CD: external PostgreSQL, Garage attachments, Phase, edge route and the platform integrations'
summary: OpenProject Community Edition pinned and deployed by the official chart with the shared PostgreSQL, a Garage bucket, Phase credentials, DNS/TLS/route, Homepage, monitoring, NetBox, Renovate and backup
type: task
status: planned
priority: critical
milestone: M025
created: 2026-12-05
updated: 2026-12-05
tags:
- openproject
- k3s
- argocd
- postgresql
- garage
depends_on: []
related:
- M025
- ADR-022
related_decisions:
- ADR-027
- ADR-022
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence:
- '2'
- '0'
- '2'
- '6'
- '-'
- '1'
- '2'
- '-'
- '0'
- '5'
- ':'
- ' '
- M
- '0'
- '2'
- '6'
- ' '
- (
- p
- l
- a
- t
- f
- o
- r
- m
- ' '
- a
- c
- c
- e
- s
- s
- i
- b
- i
- l
- i
- t
- y
- )
- ' '
- r
- e
- q
- u
- i
- r
- e
- s
- ' '
- f
- o
- r
- ' '
- O
- p
- e
- n
- P
- r
- o
- j
- e
- c
- t
- ' '
- a
- f
- t
- e
- r
- ' '
- d
- e
- p
- l
- o
- y
- m
- e
- n
- t
- ':'
- ' '
- H
- o
- m
- e
- p
- a
- g
- e
- ' '
- c
- a
- r
- d
- ' '
- o
- n
- l
- y
- ' '
- o
- n
- c
- e
- ' '
- t
- h
- e
- ' '
- a
- c
- c
- e
- p
- t
- a
- n
- c
- e
- ' '
- t
- e
- s
- t
- s
- ' '
- p
- a
- s
- s
- ','
- ' '
- v
- e
- r
- i
- f
- i
- e
- d
- ' '
- U
- R
- L
- ','
- ' '
- D
- N
- S
- ','
- ' '
- T
- L
- S
- ' '
- a
- n
- d
- ' '
- r
- o
- u
- t
- e
- ','
- ' '
- a
- ' '
- r
- e
- a
- l
- ' '
- s
- i
- g
- n
- '-'
- i
- n
- ','
- ' '
- M
- C
- P
- ' '
- a
- n
- d
- ' '
- A
- P
- I
- ' '
- r
- e
- a
- c
- h
- a
- b
- l
- e
- ' '
- w
- i
- t
- h
- ' '
- t
- o
- k
- e
- n
- s
- ' '
- a
- n
- d
- ' '
- n
- e
- v
- e
- r
- ' '
- r
- e
- d
- i
- r
- e
- c
- t
- e
- d
- ','
- ' '
- P
- o
- s
- t
- g
- r
- e
- S
- Q
- L
- ' '
- a
- n
- d
- ' '
- G
- a
- r
- a
- g
- e
- ' '
- i
- n
- t
- e
- g
- r
- a
- t
- i
- o
- n
- ' '
- s
- h
- o
- w
- n
- ;
- ' '
- A
- u
- t
- h
- e
- n
- t
- i
- k
- ' '
- o
- n
- l
- y
- ' '
- w
- h
- e
- r
- e
- ' '
- C
- o
- m
- m
- u
- n
- i
- t
- y
- ' '
- E
- d
- i
- t
- i
- o
- n
- ' '
- s
- u
- p
- p
- o
- r
- t
- s
- ' '
- i
- t
- ' '
- (
- l
- o
- c
- a
- l
- ' '
- a
- c
- c
- o
- u
- n
- t
- s
- ','
- ' '
- A
- D
- R
- '-'
- '0'
- '2'
- '7'
- )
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
  authorization: 'granted 2026-12-05: the operator''s directive ''Autonomous Engineering Continuation and OpenProject Migration'' and ADR-021; Community Edition only (no purchase, trial or Enterprise feature); no deletion of Plane''s database, object storage, volumes or repositories without the operator''s explicit approval'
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

# OpenProject on k3s through Argo CD: external PostgreSQL, Garage attachments, Phase, edge route and the platform integrations

## Goal

OpenProject Community Edition runs at https://openproject.doku-lab.net on k3s, deployed by its official Helm chart through Argo CD at a pinned release with immutable image references, using the shared PostgreSQL cluster, a dedicated Garage bucket for attachments and Phase for its credentials, with every integration of the service contract that applies.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's decision of 2026-12-05: OpenProject Community Edition replaces Plane (reasons: native MCP for agents, REST API v3, project hierarchy, work package relations, saved queries and boards). A migration of the project-management backend, not a restart of the program: every task identifier, milestone, dependency, decision and piece of evidence is kept. The other workstreams (M023, M024) keep their capacity.
- Verified facts about the release, the chart, the database requirements, S3 settings, authentication in Community Edition and the MCP server are collected first in `docs/reference/external/` (the lead's research of 2026-12-05 is the starting point); nothing is taken from memory, and the release line the operator named (18.0.x) is checked against the release notes on the day of the deployment.
- Layer ownership (AGENTS.md): Argo CD application from the start (ADR-011), no bundled PostgreSQL (ADR-023, `services/data-services-exceptions.yaml` for any bundled cache that has no central counterpart, with the reason), one database and one application role on the shared cluster through the existing PostgreSQL tooling, bucket and scoped key through `services/garage/buckets.yaml`, secrets through `scripts/secrets.py` into a Kubernetes Secret (never in Git).
- The shared PostgreSQL is not upgraded or changed for this service; an extension the release requires and the cluster lacks is a separate reviewed task. pgvector is assessed separately and is not installed unless the release cannot start without it.
- k3s capacity read on 2026-12-05: three servers with 8, 8 and 6 GiB allocatable, 51 to 62 % of memory in use, memory limits already overcommitted (123 to 153 %): requests and limits are set from the chart's documented needs and measured after the rollout; Plane's pods are freed only at its retirement.
- Authentik (ADR-017): single sign-on only if this release supports OpenID Connect in Community Edition without a licence; otherwise local accounts, and the blueprint is left for later. A local administrator is kept in every case. The operator's own account is the operator's step: the task gives the exact minimal procedure.
- Garage runs on the NAS's single USB-backed pool: fine for attachments, never described as resilient. Direct browser uploads need a CORS rule on the bucket or are turned off: decide from the release's documentation and test both the upload and the download path through the edge pair.

## Acceptance criteria

- [ ] The release, chart version and image digests are pinned in Git and tracked by Renovate; no floating tag.
- [ ] `make openproject-check` (offline: values, rendered objects, no bundled database, secrets by reference, resource limits) runs in Validate and passes without helm where the gate has none (SKIPPED lines named).
- [ ] The database and role exist on the shared cluster (created by the existing mechanism, plan before apply), with the encoding, collation and extensions the release documents; no superuser for the application.
- [ ] The Garage bucket and its scoped key exist; upload, download, deletion and a refused access to another bucket are shown with the application's key; object integrity is checked by checksum.
- [ ] DNS answer, route and TLS through the front door that applies (`tests/edge.py` or the Traefik route), Homepage card with a health indicator, monitoring and alerting, NetBox registration, service catalog and guide, backup requirement in the coverage matrix (`docs/architecture/backup-and-recovery.md`).
- [ ] Public registration is off; the initial administrator is created without its password appearing in any output; service identities are separate from the operator's account.
- [ ] Operational acceptance from a browser and through the API: sign in, create a project and a work package, attach a file, read it back; healthy pods alone do not count.
- [ ] An isolated restore of the database with its attachments and application secrets is demonstrated before cutover (with TASK-070's mechanism when it is live, a dump and a bucket copy before that).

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
