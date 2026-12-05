---
title: TASK-087 — Self-contained Plane work items and the documentation ownership model (Plane, Git and Forgejo, Wiki.js)
description: Plane work items carry the full task content (goal, scope, acceptance, verification, evidence, decisions) with immutable source links; ADR-022 records who owns what; durable exports and Plane backup
published: true
tags:
- task
- in-progress
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-087 — Self-contained Plane work items and the documentation ownership model (Plane, Git and Forgejo, Wiki.js)

> **ID:** TASK-087 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [32c6b61ff1ca](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/32c6b61ff1ca8d7e6a4cd77e55ae94cecca3daf7/tasks/TASK-087-self-contained-plane-work-items-and-the-documentation-owners.md) · `tasks/TASK-087-self-contained-plane-work-items-and-the-documentation-owners.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-087-self-contained-plane-work-items-and-the-documentation-owners.md)
>
> **Related:** [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [TASK-056 — Plane as the program's task interface: API integration for tasks, dependencies, boards and agent assignments](/tasks/task-056-plane-as-the-program-s-task-interface-api-integration-for-ta)

## Goal

An implementation agent retrieves its assignment from Plane and understands what it must accomplish even if the
Markdown task file was renamed, moved or removed (operator, 2026-12-05). Today a work item's description is a short
summary, metadata and a link to the task file.

Ownership model to record in ADR-022 and the related contracts:

- **Plane** owns operational engineering management after the validated ownership transition: objectives and scope,
  acceptance criteria, priorities and assignments, backlogs and milestones, dependencies and blockers, discussions,
  progress, review and verification status, completion summaries, newly discovered work.
- **Git** stays authoritative for source, infrastructure configuration, technical documentation, decisions,
  contracts, SDK specifications, runbooks, the knowledge graph, tests and implementation evidence; **Forgejo** for
  pull requests, CI, releases and published artifacts.
- **Wiki.js** is the reader's portal, published from Git (TASK-088); never a second source.

## Scope

- The reconciliation renders the task's meaningful content into the work item's description: goal and context,
  scope and constraints, acceptance criteria (as a checklist), implementation requirements, verification procedures,
  tests, completion evidence and summary, related decisions and dependencies; headings, checklists, tables and code
  blocks kept where Plane's editor supports them (verify on Plane 1.5.1 what survives; no invented API).
- Links to the Markdown record are kept for traceability, with the commit the content was rendered from; Forgejo
  references to source documents, commits, pull requests, CI and releases stay; Wiki.js links are added where they
  help a person (architecture, guide, decision, recovery procedure) and are never the only way to the content.
- Task content is untrusted data for a worker as before: rendering must not turn task text into trusted instructions
  or commands, and a description never carries a secret (the harness content scan applies before rendering).
- Idempotent: an unchanged task produces no write; a person's edit of a description in Plane is detected and
  reported under the ownership mode in force, never silently overwritten once Plane is authoritative.
- Plane Pages stay light: project overview, current planning context, links to the portal; no copy of the knowledge
  base. Views unchanged.
- Durable exports of the work items (a versioned export a person can read without Plane) and Plane's database and
  uploads in the backup initiative (TASK-070); neither Plane nor Wiki.js becomes a dependency for recovering the
  infrastructure that hosts them.
- Markdown task files are preserved during the transition; nothing historical is deleted. Once Plane is
  authoritative, the files are no longer maintained by hand as a duplicate: state how they are frozen or generated.

## Acceptance criteria

- [ ] A worker's `plane-task.py mine` returns an assignment that is complete without the repository's task file
- [ ] Descriptions render headings, checklists, tables and code blocks as far as Plane 1.5.1 supports, checked in
      the UI on three real tasks (one planned, one in progress, one completed with evidence)
- [ ] Source link with the commit, Forgejo references and useful Wiki.js links present; no secret in any description
- [ ] No loop, no stale overwrite, no duplicate item, no lost operator or worker comment (tests for each)
- [ ] ADR-022 and the orchestration guide state the ownership model; export and backup mechanisms documented and
      exercised once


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
