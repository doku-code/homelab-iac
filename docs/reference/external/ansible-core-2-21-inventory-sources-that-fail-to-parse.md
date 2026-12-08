---
title: 'ansible-core 2.21: inventory sources that fail to parse'
description: 'ansible-core 2.21.7 (ansible 14.4.0): an unparsable inventory source only warns unless INVENTORY_ANY_UNPARSED_IS_FAILED is true; exit 1 then'
published: true
tags:
- cli-reference
- current
- reference
- external
- cli
- ansible
- inventory
editor: markdown
date: '2026-12-08T00:00:00.000Z'
dateCreated: '2026-12-08T00:00:00.000Z'
---

# ansible-core 2.21: inventory sources that fail to parse

> **ID:** REF-ansible-core-2-21-inventory-sources-that-fail-to-parse · **Type:** cli-reference · **Status:** current · **Updated:** 2026-12-08 · **Source:** Homelab/homelab-iac · commit [63d855f92328](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/63d855f92328ab4744838a2023b438e2b4c29e04/docs/reference/external/ansible-core-2-21-inventory-sources-that-fail-to-parse.md) · `docs/reference/external/ansible-core-2-21-inventory-sources-that-fail-to-parse.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/ansible-core-2-21-inventory-sources-that-fail-to-parse.md)
>
> **Related:** [Operating-system patching: how each class of host is patched, read and restarted](/docs/guides/operating-system-patching) · [TASK-132 — Operating-system patch management: inventory of how guests, Proxmox, PBS and TrueNAS are updated, with maintenance windows](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-132-operating-system-patch-management-inventory-of-how-guests-pr.md)

## Purpose

`make os-patching-report` reads several inventory sources (`-i netbox.yml -i proxmox-hosts.yml -i pbs.yml`). When the
NetBox source cannot be read (NetBox down, a wrong token), ansible-core by default only warns and goes on with the
other sources: every VM silently drops out of the run. This page records the setting that makes it fatal.

## Commands

| Setting | Environment / ini | Default | Effect |
|---------|-------------------|---------|--------|
| `INVENTORY_ANY_UNPARSED_IS_FAILED` | `ANSIBLE_INVENTORY_ANY_UNPARSED_IS_FAILED`; `[inventory] any_unparsed_is_failed` | false | true: any one source that no plugin parses is a fatal error \[verified: source\] |
| `INVENTORY_UNPARSED_IS_FAILED` | `ANSIBLE_INVENTORY_UNPARSED_FAILED` (no `_IS_`); `[inventory] unparsed_is_failed` | false | true: fatal only when *every* source fails, so it does not catch one lost source among three \[verified: source\] |

## Usage example

```
ANSIBLE_INVENTORY_ANY_UNPARSED_IS_FAILED=True ansible-playbook -i netbox.yml -i static.yml play.yml
```

With an `nb_inventory` source whose endpoint does not resolve and a static source beside it: exit 1, "Failed to parse
inventory with 'auto' plugin", no play runs. Without the setting: exit 0, the same text as a `[WARNING]`, and the
play runs on the static hosts only \[observed: project, 2026-12-08\].

## Known limitations

- A source that parses but returns no host (NetBox answers with an empty result) is not an error for either setting:
  `make os-patching-report` checks that separately (a floor of collected hosts from NetBox-sourced classes).

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-08 | `ansible-config list` on ansible-core 2.21.7; `--list-hosts` with and without the setting, an unresolvable NetBox endpoint and a local static source | exit 1 with, exit 0 and a warning without |
