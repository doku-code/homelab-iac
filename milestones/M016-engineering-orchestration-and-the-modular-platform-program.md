---
id: M016
title: Engineering orchestration and the modular platform program
summary: One lead Claude Code session coordinates up to four delegated agents across repositories, with a durable backlog in tasks/ and a verified recovery procedure; foundation for the modular SDK initiative.
type: milestone
status: active
priority: high
created: 2026-12-04
updated: 2026-12-04
tags: [agents, orchestration, sdk, packages]
related_tasks: [TASK-047, TASK-048, TASK-064]
related_decisions: []
related: [GUIDE-engineering-orchestration]
depends_on: []
completion_criteria:
- The lead session can launch, message, monitor, stop and resume delegated agents, verified and documented
- tasks/ carries the program backlog for delegated and multi-repository work, validated offline
- Workers cannot read the operator credentials (separate identity), verified
- The modular SDK initiative has its tasks, contracts and first package published and consumed
---

# Engineering orchestration and the modular platform program

## Objective

One lead Claude Code session runs the DokuLab engineering program: it delegates bounded work to at most four
agents at a time, keeps a durable backlog in `tasks/`, and recovers its state after any interruption. On that
foundation, homelab-iac is split into independently versioned SDK repositories (OpenTofu modules, Ansible
collections, Python tooling, Windmill workflows) published through Forgejo packages, maintained by Renovate and
consumed by the environment repository. The operator provides the full modular architecture mandate separately.

## Scope

In scope:

- Orchestration foundations: [guide](../docs/guides/engineering-orchestration.md), worker permission profile,
  `program` block on tasks, recovery procedure (TASK-047).
- Upcoming workstreams, each registered as tasks when its prerequisites are met: modularization of homelab-iac,
  SDK repositories and Forgejo package distribution, Renovate, Plane, separate worker identity.

Out of scope:

- Changes to the upstream agent harness without the operator's authorization.
- Forgejo Kanban synchronization.

## Expected deliverables

- Orchestration guide, worker profile, `program` block and board (TASK-047, done).
- Separate worker identity (TASK-048).
- SDK repositories, package publication and consumer adoption: tasks follow the operator's architecture mandate.

## Dependencies

- Live operations keep the gates of `AGENTS.md`; new services (Renovate, Plane) follow ADR-020/ADR-011 placement
  and ADR-017 sign-on.

## Acceptance criteria

- [x] The lead session can launch, message, monitor, stop and resume delegated agents, verified and documented
- [x] tasks/ carries the program backlog for delegated and multi-repository work, validated offline
- [x] Workers cannot read the operator credentials (separate identity), verified (TASK-048, probe 2026-12-04)
- [ ] The modular SDK initiative has its tasks, contracts and first package published and consumed

## Verification evidence

| Criterion | Command / check | Result | Date |
|-----------|-----------------|--------|------|
| Agent mechanics | TASK-047 evidence | see TASK-047 | 2026-12-04 |
| Worker identity | `make agent-worker-probe` | 18 accesses refused, work area writable | 2026-12-04 |
| SDK published and consumed | | not verified | |

## Completion summary

_Not completed._
