---
title: 'TASK-085 — DNS: a dry run that applied; read-only plan target, unknown *_ARGS refused, one resolver at a time'
description: make dns-configure DNS_ANSIBLE_ARGS=--check applied for real on 2026-12-04 because the target read no such variable; reconstruct and verify the change, add a genuine read-only plan and a guard against ignored pass-through variables.
published: true
tags:
- task
- completed
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# TASK-085 — DNS: a dry run that applied; read-only plan target, unknown *_ARGS refused, one resolver at a time

> **ID:** TASK-085 · **Type:** task · **Status:** completed · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [e319bc3ad20a](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/e319bc3ad20afa85a56514aa55393f817cbb44b8/tasks/TASK-085-dns-a-dry-run-that-applied-read-only-plan-target-unknown-arg.md) · `tasks/TASK-085-dns-a-dry-run-that-applied-read-only-plan-target-unknown-arg.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-085-dns-a-dry-run-that-applied-read-only-plan-target-unknown-arg.md)

## Goal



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

On 2026-12-04 at 23:54 UTC the lead ran `make dns-configure DNS_CONFIGURE_APPROVED=yes DNS_ANSIBLE_ARGS=--check`
as a dry run. The target read no such variable, Make ignored it, and the playbook applied on both DNS servers.

What changed, reconstructed from the servers' journals, file times and Git: per server five tasks reported a change:
the package metadata refresh (reports a change on every run), the rendered `/etc/adguardhome/desired.yaml`, and the
three handlers that stop AdGuard Home, put the configuration in place and start it. No other managed file has a
modification time after 2026-11-27. The only content difference in Git since the previous apply is the rewrite
`s3.doku-lab.net -> 192.168.0.21` (commit 4d1b77b0f), which was the next step of the Garage checklist. Both servers
restarted AdGuard Home in the same second (23:54:47 to 23:54:48): the LAN had no resolver for about one second.

Verified afterwards: all 36 local answers of `ansible/vars/dns.yml` are correct on 192.168.0.70 and 192.168.0.71,
and both resolve an outside name.

Corrections: `make dns-configure-plan` is a read-only plan (check mode with diffs; it wrote nothing and restarted
nothing when run); `dns-configure` reads `DNS_ANSIBLE_ARGS`; the Makefile refuses a `*_ARGS` variable that no target
reads, instead of ignoring it; the play changes one server at a time and stops if the first fails. Of 66 playbook
invocations in the Makefile, 9 have a pass-through; for the others the guard now makes a mistaken dry run fail.

Also seen, not corrected here: `serial-getty@ttyS0` restarts every 10 seconds on both DNS VMs (journal noise).
