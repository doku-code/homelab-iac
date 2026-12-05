---
id: TASK-099
title: 'Platform service inventory and remediation matrix: every deployed service against Homepage, DNS, routes, Authentik, NetBox and monitoring'
summary: A live, classified inventory of every service and a remediation matrix of what a person or a machine consumer cannot use, with evidence per finding
type: task
status: in-progress
priority: high
milestone: M026
created: 2026-12-05
updated: 2026-12-05
tags:
- accessibility
- inventory
- homepage
- authentik
- dns
depends_on: []
related:
- M026
related_decisions:
- ADR-017
- ADR-020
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
- r
- e
- g
- i
- s
- t
- e
- r
- e
- d
- ' '
- f
- r
- o
- m
- ' '
- t
- h
- e
- ' '
- o
- p
- e
- r
- a
- t
- o
- r
- ' '
- d
- i
- r
- e
- c
- t
- i
- v
- e
- ' '
- o
- n
- ' '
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
- ;
- ' '
- t
- h
- e
- ' '
- l
- e
- a
- d
- ' '
- r
- e
- a
- d
- ' '
- t
- h
- e
- ' '
- f
- i
- r
- s
- t
- ' '
- f
- a
- c
- t
- s
- ' '
- l
- i
- v
- e
- ' '
- (
- s
- i
- g
- n
- '-'
- i
- n
- ' '
- c
- h
- e
- c
- k
- ' '
- p
- a
- s
- s
- e
- s
- ' '
- f
- o
- r
- ' '
- t
- e
- n
- ' '
- a
- p
- p
- l
- i
- c
- a
- t
- i
- o
- n
- s
- ' '
- a
- n
- d
- ' '
- f
- a
- i
- l
- s
- ' '
- f
- o
- r
- ' '
- p
- b
- s
- ','
- ' '
- H
- u
- b
- b
- l
- e
- ' '
- p
- a
- t
- h
- ' '
- w
- o
- r
- k
- s
- ' '
- f
- o
- r
- ' '
- t
- h
- e
- ' '
- a
- d
- m
- i
- n
- i
- s
- t
- r
- a
- t
- o
- r
- ','
- ' '
- G
- a
- r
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
- p
- e
- n
- s
- ' '
- t
- h
- e
- ' '
- S
- '3'
- ' '
- A
- P
- I
- ','
- ' '
- n
- a
- m
- e
- s
- ' '
- r
- e
- s
- o
- l
- v
- e
- ' '
- o
- n
- l
- y
- ' '
- i
- n
- t
- e
- r
- n
- a
- l
- l
- y
- )
- ' '
- a
- n
- d
- ' '
- s
- t
- a
- r
- t
- e
- d
- ' '
- t
- h
- e
- ' '
- r
- e
- a
- d
- '-'
- o
- n
- l
- y
- ' '
- a
- u
- d
- i
- t
- ' '
- t
- h
- a
- t
- ' '
- w
- r
- i
- t
- e
- s
- ' '
- t
- h
- e
- ' '
- i
- n
- v
- e
- n
- t
- o
- r
- y
- ' '
- a
- n
- d
- ' '
- m
- a
- t
- r
- i
- x
program:
  repo: homelab-iac
  stage: implementation
  agent: audit-access (in-process read-only agent, opus, medium); lead
  workspace: main checkout, read-only (report under .local/reviews)
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-05: the operator''s directive ''Platform Accessibility, Authentication and Homepage Remediation'' and ADR-021 (routine changes, non-destructive accessibility tests, Homepage corrections, documentation); significant security changes, broad permission expansion, critical networking changes, destructive operations and irreversible migrations keep their approval; DNS changes only after a genuine read-only plan'
  workstream: Infrastructure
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

# Platform service inventory and remediation matrix: every deployed service against Homepage, DNS, routes, Authentik, NetBox and monitoring

## Goal

A live inventory of every deployed service (k3s, Proxmox VMs and containers, TrueNAS apps, remaining Compose deployments, external and engineering services), classified as active, planned, deprecated, migrating or retired, reconciled against Homepage, Authentik, DNS, the edge pair, Traefik, NetBox, Argo CD, Phase references, monitoring, the catalog and the wiki, with a remediation matrix of every point where a consumer cannot use a service.

## Context

Relevant documents, prior decisions and existing implementations to reuse:

- Operator's directive of 2026-12-05: several services are healthy internally but not usable from a person's browser (the Hubble and Garage cards do not respond, the Plane card is still shown as an active application, authentication is inconsistent). A healthy pod, a readiness probe, a metrics scrape or an internal API call is not evidence of accessibility: the evidence is the request path a person or a machine consumer really takes (device, DNS, TLS, edge proxy, authentication middleware, ingress, application).
- Read on 2026-12-05 from the workstation (192.168.0.39, operator LAN): names resolve only on the internal resolver, by design; the sign-in check `scripts/sso-check.py` passes for argocd, grafana, netbox, windmill, homepage, proxmox, wiki, headlamp, media and hubble and fails for pbs (HTTP 502: the guest does not exist yet, TASK-066). Plane, Forgejo, Phase, Jellyfin, Seerr, Garage and OpenProject are not covered by it.
- Hubble: unauthenticated request redirected to Authentik, signed in HTTP 200, a signed-in call to its streaming API reaches the backend; the operator's own account last used it on 2026-12-04; no later attempt is visible anywhere because Traefik writes no access log (TASK-103). Its route admits 192.168.0.0/24 only.
- Garage's card opens the S3 API (HTTP 403 XML without a signature): a machine endpoint with no page (TASK-100, TASK-101). Plane answers at its root and is being replaced (M025).
- Sources: `services/homepage/config`, `ansible/vars/dns.yml`, `ansible/vars/edge.yml`, the Traefik routes of each `services/*/access.yaml`, `services/authentik/blueprints`, `tests/authentik.py` (clients, forward authentication, exceptions), `services/observability`, `tests/service-integration.py`, the OpenTofu roots under `stacks/`. Obsolete configuration and old documents are not proof of deployment.
- Discovery is read-only and separate from correction; each correction is a task of this milestone or an existing one.

## Acceptance criteria

- [ ] The inventory lists for each service: where it runs, deployed version, user-facing URL, internal endpoint, expected reach, human authentication, Authentik status, machine consumers and their authentication, Homepage card, DNS and TLS state, monitoring, NetBox, documentation, owner and recovery requirement, class.
- [ ] Each name behind the edge pair is requested at both edge nodes and the answers compared.
- [ ] The remediation matrix names for each finding what a person experiences, where in the path it breaks, the evidence, the smallest correction and the task that carries it; nothing remains without a task.
- [ ] The inventory is published as a document of the repository (and so in Wiki.js) without addresses or names the publication rules exclude, and the catalog is corrected where it disagreed with reality.
- [ ] What only a person in a browser can verify is listed as the operator's acceptance step, separate from the automated checks.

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
