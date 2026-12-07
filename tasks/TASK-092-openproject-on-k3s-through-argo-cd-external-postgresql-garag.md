---
id: TASK-092
title: 'OpenProject on k3s through Argo CD: external PostgreSQL, Garage attachments, Phase, edge route and the platform integrations'
summary: OpenProject Community Edition pinned and deployed by the official chart with the shared PostgreSQL, a Garage bucket, Phase credentials, DNS/TLS/route, Homepage, monitoring, NetBox, Renovate and backup
type: task
status: in-progress
priority: critical
milestone: M025
created: 2026-12-05
updated: 2026-12-07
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
- '2026-12-05: M026 (platform accessibility) requires for OpenProject after deployment: Homepage card only once the acceptance tests pass, verified URL, DNS, TLS and route, a real sign-in, MCP and API reachable with tokens and never redirected, PostgreSQL and Garage integration shown; Authentik only where Community Edition supports it (local accounts, ADR-027)2026-12-05: first delivery (chart 15.0.0, image 18.0.1-slim by digest, external PostgreSQL with allow-listed extensions, Garage bucket with quota and CORS, secrets from Phase, LAN-only route, local accounts). The lead rendered the chart with helm and corrected two workload names in the test. Review round 1: one blocker (the S3 key Secret shared a name with a Secret the chart renders), three majors (rendered checks never ran without helm, the Argo CD project step missing from the order, no NetworkPolicy for the unauthenticated cache); worker on them. Not deployed'
- '2026-12-05 review round 1 fixed by the worker (blocker: the external S3 Secret renamed; rendered fixture, argocd-access step, network policies, retry, account without token); the lead rendered chart 15.0.0 with helm as the committed fixture (integrate/task-092 5854d9f5a); tests pass with and without helm; round 2 requested.'
- '2026-12-05 review round 2 (opus, high) on 5854d9f5a: merge; the ten round-1 items fixed; two minors and nits applied by the lead (the resync without a revision, the seeder alert also reading the Job''s Failed condition, the project step run from main after the merge, the sign-on wiring check matching Authentik''s host name). The card says being deployed until the live acceptance. From the reviewer''s memory and to observe live: Cilium admitting kubelet probes under the default-deny policy, Argo CD''s ordering of the account before the pods, the failed count of a Job whose pods restart in place.'
- '2026-12-07 06:40Z live (lead): monitoring and alerting. The agent configuration of the observability VM carries the probe again (blackbox probe openproject on /health_checks/default: probe_success 1), the alerts OpenProjectWorkerUnavailable and OpenProjectSeederFailed are loaded in vmalert and inactive; ServiceNotAnswering covers the web interface through the probe.'
- '2026-12-07: Records pass (TASK-114): stage ci → operational-verification: merged and gated, CI success on main 8d659dde31, first sync Synced and Healthy (rows above); the live acceptance remains (''Not done yet'' row). Worker and reviewer fields cleared (rows of 2026-12-07)'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: passed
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
| Merged and gated | cand/b8 through the merge gate (two passes, the workflow file changed); CI success | main 8d659dde31 | 2026-12-07 |
| Secrets | three values generated into the store (`/openproject` two, `/postgresql` one), none printed; key names present; four Secrets applied in the namespace, the chart's own beside them | `make openproject-secrets-init`, `kubectl get secrets` | 2026-12-07 |
| Database | role, database and the three extensions created on the leader (pg-03), nothing else changed on the members; `btree_gist`, `pg_trgm`, `unaccent` in `pg_catalog`; role flags super, createdb, createrole all false; 260 tables after the migrations; cluster: leader and two standbys streaming, lag 0 | `make postgresql-configure` (check mode first: no change before the application step), `psql` on the leader | 2026-12-07 |
| Garage | key, bucket, grant, 20 GiB quota and the CORS rule created; plan again "Garage matches services/garage/buckets.yaml"; with the application's key: its own bucket lists (200), `plane-uploads` and `garage-selftest-a` answer 403 AccessDenied for list and put | `make garage-buckets-plan/apply`, S3 requests signed with the key | 2026-12-07 |
| DNS | both resolvers and the shared address answer `192.168.0.45`; before the run this was the only name of `ansible/vars/dns.yml` that differed from the live answers (37 names compared); other names and outside names still answer | `make dns-configure-plan`, `make dns-configure` (the guide named the wrong targets: corrected) | 2026-12-07 |
| Argo CD project | diff showed one namespace and one chart repository added, nothing else | `kubectl diff`, `make argocd-access` | 2026-12-07 |
| First sync | application Synced, Healthy; seeder Job complete in 73 s; web and worker 1/1 after about 9 minutes; health check HTTP 200; `/mcp` without a token HTTP 401; web 876 Mi, worker 719 Mi at rest (worker close to its expected 768 Mi: checklist step 11 after a day) | `make openproject-deploy`, `make openproject-status` | 2026-12-07 |
| Homepage | deployed with the card | `make homepage-deploy` | 2026-12-07 |
| Not done yet | the probe and the two alerts (the agent configuration on `main` does not validate: a stray brace from an earlier merge, corrected by the next change); sign-in, first project, attachment up and down, demonstration projects (the administration tool, in review); isolated restore | | 2026-12-07 |

## Completion summary

_Not completed._
