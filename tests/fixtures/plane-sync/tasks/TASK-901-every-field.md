---
id: TASK-901
title: Every field of a program task
summary: A fixture with each field the adapter reads, `code` and **bold** included.
type: task
status: in-progress
priority: critical
milestone: M017
related_milestones:
- M018
- M017
depends_on:
- TASK-902
- TASK-800
- TASK-999
program:
  repo: doku-automation/doku-example-sdk + Homelab/homelab-iac
  stage: implementation
  agent: task-901-worker
  workspace: /srv/agent-work/task-901
  branch: task/task-901
  pr: https://git.doku-lab.net/Homelab/homelab-iac/pulls/901
  ci: pending
  artifacts:
  - doku-example 0.1.0
  blockers:
  - waits for a review
  authorization: 'granted 2026-12-04: ADR-021'
  workstream: Automation SDK
---

# Every field of a program task

## Goal

Ship the example SDK so that a worker can build on it without reading this file.

## Acceptance criteria

- [ ] The example package builds from a clean clone
