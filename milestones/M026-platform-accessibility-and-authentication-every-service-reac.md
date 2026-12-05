---
id: M026
title: 'Platform accessibility and authentication: every service reachable, signed in and verified as a person uses it'
summary: Inventory, Homepage, DNS, TLS and routes, Authentik, machine credentials, request logs and synthetic checks, so that each service is usable by its human and automated consumers
type: milestone
status: active
priority: high
created: 2026-12-05
updated: 2026-12-05
tags:
- accessibility
- authentik
- homepage
- observability
related_tasks:
- TASK-099
- TASK-100
- TASK-101
- TASK-102
- TASK-103
- TASK-104
- TASK-062
- TASK-092
- TASK-096
- TASK-098
related_decisions:
- ADR-017
- ADR-020
- ADR-027
related: []
depends_on: []
completion_criteria: []
---

<!--
Milestone: a meaningful development outcome, not daily activity.
Create when: a body of work produces a verifiable outcome worth tracking as a unit.
Status vocabulary: planned | active | blocked | completed | cancelled.
Rule: status becomes `completed` only after every acceptance criterion is verified
and the evidence is recorded below. An agent's claim is not evidence.
-->

# Platform accessibility and authentication: every service reachable, signed in and verified as a person uses it

## Objective

The platform works as one system a person can enter, sign in to, operate and monitor: every active service is inventoried and classified, every Homepage card opens something usable, human sign-in goes through Authentik wherever the installed edition supports it and is a documented exception elsewhere, machine consumers keep their protocol-native credentials, failed requests can be traced in the logs, and synthetic checks watch each user-facing name. Reused tasks: TASK-062 (the permanent service contract and its consistency checks), TASK-092 (OpenProject's card and integration), TASK-096 (OpenProject's identities, API and MCP authentication and negative-access tests), TASK-098 (Plane's card and Authentik entry removed at cutover), TASK-066 (PBS, whose Authentik entry waits for the guest).



## Scope

In scope:

-

Out of scope:

-

## Expected deliverables

-

## Dependencies

-

## Acceptance criteria

- [ ] Every active service is inventoried and classified; every applicable Homepage card has a reachable, meaningful destination.
- [ ] Hubble's interface is usable by the operator; Garage has an appropriate destination and its S3 consumers work unchanged.
- [ ] Plane's and OpenProject's entries reflect the migration state; OpenProject is accessible after its deployment.
- [ ] Authentik's integrations are audited and corrected; Forgejo's authentication is verified; native sign-in is used where supported and each exception is documented.
- [ ] Machine-to-machine authentication still works everywhere; DNS, TLS and routing checks pass from the operator network.
- [ ] Authentication and routing logs are available without secrets; automated accessibility checks run and alert.
- [ ] Remaining issues are explicit tasks with evidence; the accessibility contract is documented and enforced for new services.
- [ ] Automated checks and the operator's own browser acceptance are reported separately.

## Verification evidence

| Criterion | Command / check | Result | Date |
|-----------|-----------------|--------|------|
| | | not verified | |

## Completion summary

_Not completed._
