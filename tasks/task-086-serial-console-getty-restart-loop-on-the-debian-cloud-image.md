---
title: TASK-086 — Serial console getty restart loop on the Debian cloud-image VMs
description: 'serial-getty@ttyS0 restarts every 10 s on VMs without a serial device (kernel console=ttyS0): give the VMs a serial device through the module or mask the unit in the baseline role, fleet-wide'
published: true
tags:
- task
- planned
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-086 — Serial console getty restart loop on the Debian cloud-image VMs

> **ID:** TASK-086 · **Type:** task · **Status:** planned · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [33084aa8ee8b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/33084aa8ee8bce2ff41cc308c34a6122a9c34da1/tasks/TASK-086-serial-console-getty-restart-loop-on-the-debian-cloud-image.md) · `tasks/TASK-086-serial-console-getty-restart-loop-on-the-debian-cloud-image.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-086-serial-console-getty-restart-loop-on-the-debian-cloud-image.md)

## Goal

Stop the restart loop of `serial-getty@ttyS0` on every VM built from the Debian cloud image (found while reconstructing
the DNS change of TASK-085). Each VM logs two lines every 10 seconds, which is noise in Loki and hides real messages.

Options to compare, smallest first:

- an optional serial device in `headless-vm` of doku-tofu-modules (default off, so existing roots plan unchanged); a
  root that sets it gets a working `qm terminal` console as well. An existing VM takes the device at its next stop and
  start, never by a forced reboot of a critical guest;
- masking the unit in the baseline role of the Ansible collection when the VM has no serial device.

Acceptance: `NRestarts` no longer grows on a new disposable VM and, after their next planned restart or role run, on
the DNS VMs; no reboot of DNS, Forgejo or the PostgreSQL nodes is made for this alone.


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
