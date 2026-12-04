---
title: ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)
description: 'Proposal: Plane owns the work state of program tasks (sync with create-only state); tasks/ keeps definition, evidence and the program block.'
published: true
tags:
- decision
- proposed
- plane
- program
- ownership
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)

> **ID:** ADR-022 · **Type:** decision · **Status:** proposed · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d.md)

**Status: proposed.** The switch is the operator's decision; nothing changes until this record is accepted.

## Context

Since 2026-12-04, `make plane-sync-apply` publishes every task with a program block from `tasks/` to the Plane project
HOMEL (external source `homelab-iac/tasks`, TASK-056). The sync is one-way and `tasks/` is authoritative for
everything it publishes: `--state-policy own` sets each item's state from the task's status and stage, and the labels
in the namespaces `repo:`, `stage:` and `milestone:` follow the task file. Everything else in Plane belongs to
whoever edits it.

Validation evidence (TASK-056):
- a live double-apply on a throw-away project;
- the first apply to HOMEL: 16 items, 21 labels and 10 relation sets;
- the second apply: 0 operations, and the plan after it is empty;
- a description edited by hand is detected and restored;
- links, code and emphasis survive Plane's sanitiser.

As long as the state is set from Git, a person who moves a card in Plane sees it moved back by the next apply. A
board people can use needs one owner for the state.

## Decision

Proposed. Plane becomes authoritative for the **work state** of a program task. `tasks/` keeps the task's
**definition and record**:
- the title, the summary (rendered as the Plane description), the acceptance criteria and the verification commands;
- the evidence table, the completion summary, and the `program` block;
- the `status` that `harness check` requires evidence for.

How it runs:
- The sync switches to `--state-policy create-only`: the state is set when the item is created and is Plane's
  afterwards.
- The labels in `repo:`, `stage:` and `milestone:` stay derived from Git.
- Moving a task to `completed` in Git still needs its evidence (AGENTS.md), however its card is placed.
- A difference between Plane's state and the task's `status` is reported by a read-only check, never written back
  automatically in either direction.

## Alternatives considered

- **Git keeps everything (today).** This is simple and keeps a single audit trail. Plane is then only a view, and
  any change made there is lost on the next apply.
- **Two-way sync.** Plane edits would be written back into `tasks/`. That needs conflict rules and a writer to the
  repository. It doubles what can go wrong, which this program avoids (one owner per concern, AGENTS.md).
- **Plane owns the tasks entirely.** The tasks would leave Git. That loses the reviewed history, `harness check`
  and the evidence the program records; ADR-021 relies on those.

## Consequences

Positive:
- People and agents can move work in Plane without it being reverted.
- Git keeps the reviewed record and the evidence rule.

Negative: the task's `status` and Plane's state can drift. The drift check makes that visible, but nothing
reconciles it automatically.

Follow-ups when this is accepted:
- Switch `plane-sync-*` to `create-only`.
- Add the read-only drift report.
- Update the Plane guide and the program architecture document.
- Decide whether `program.stage` keeps its `stage:` label, or the label follows Plane's state.
