---
title: 'TASK-083 — Disposable VM: provisioning waits 15 minutes for a guest agent that Ansible installs later'
description: OpenTofu waits the provider's full agent timeout because the image has no qemu-guest-agent; make the wait configurable in the published module (or ship the agent in the image) so a small VM is ready in minutes.
published: true
tags:
- task
- in-progress
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-083 — Disposable VM: provisioning waits 15 minutes for a guest agent that Ansible installs later

> **ID:** TASK-083 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [fc503fab50e4](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/fc503fab50e4a63ea67608408e35f08555e62683/tasks/TASK-083-disposable-vm-provisioning-waits-15-minutes-for-a-guest-agen.md) · `tasks/TASK-083-disposable-vm-provisioning-waits-15-minutes-for-a-guest-agen.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-083-disposable-vm-provisioning-waits-15-minutes-for-a-guest-agen.md)
>
> **Related:** [TASK-058 — First operational workflow: provision a disposable Linux VM from one CLI](/tasks/task-058-first-operational-workflow-provision-a-disposable-linux-vm-f)

## Goal

Observed on 2026-12-04 (TASK-058, runs 1 and 2): `tofu apply` of the disposable root took 15 minutes each time. The
released module `headless-vm-disposable` (doku-tofu-modules v1.1.0) sets `agent { enabled = true }` with the provider's
default timeout; the Debian image has no `qemu-guest-agent` (Ansible installs it after OpenTofu returns), so the
provider waits the whole timeout, then goes on. cloud-init itself is done after about 3 minutes.

Options to compare: an `agent_timeout` input in the module (default unchanged, the disposable root sets a short
one), the agent installed by cloud-init, or an image that ships it.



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
