---
id: REF-ansible-core-2-21-inventory-sources-that-fail-to-parse
title: "ansible-core 2.21: inventory sources that fail to parse"
summary: "ansible-core 2.21.7 (ansible 14.4.0): an unparsable inventory source only warns unless INVENTORY_ANY_UNPARSED_IS_FAILED is true; exit 1 then"
type: cli-reference
status: current
importance: 3
technology: ansible-core
version: 2.21.7 (ansible 14.4.0, requirements-controller.txt)
source: "`ansible-config list` of the pinned ansible-core (its base.yml), and two runs of ansible-playbook --list-hosts"
source_authority: official
verified: 2026-12-08
created: 2026-12-08
updated: 2026-12-08
tags: [reference, external, cli, ansible, inventory]
related: [GUIDE-operating-system-patching]
related_tasks: [TASK-132]
related_milestones: []
related_implementations: [Makefile]
---

<!--
CLI reference: commands, flags and output formats of an external tool the project drives.
Label statements: [verified: source], [observed: project], [inferred], [unverified].
-->

# ansible-core 2.21: inventory sources that fail to parse

## Purpose

`make os-patching-report` reads several inventory sources (`-i netbox.yml -i proxmox-hosts.yml -i pbs.yml`). When the
NetBox source cannot be read (NetBox down, a wrong token), ansible-core by default only warns and goes on with the
other sources: every VM silently drops out of the run. This page records the setting that makes it fatal.

## Commands

| Setting | Environment / ini | Default | Effect |
|---------|-------------------|---------|--------|
| `INVENTORY_ANY_UNPARSED_IS_FAILED` | `ANSIBLE_INVENTORY_ANY_UNPARSED_IS_FAILED`; `[inventory] any_unparsed_is_failed` | false | true: any one source that no plugin parses is a fatal error [verified: source] |
| `INVENTORY_UNPARSED_IS_FAILED` | `ANSIBLE_INVENTORY_UNPARSED_FAILED` (no `_IS_`); `[inventory] unparsed_is_failed` | false | true: fatal only when *every* source fails, so it does not catch one lost source among three [verified: source] |

## Usage example

```
ANSIBLE_INVENTORY_ANY_UNPARSED_IS_FAILED=True ansible-playbook -i netbox.yml -i static.yml play.yml
```

With an `nb_inventory` source whose endpoint does not resolve and a static source beside it: exit 1, "Failed to parse
inventory with 'auto' plugin", no play runs. Without the setting: exit 0, the same text as a `[WARNING]`, and the
play runs on the static hosts only [observed: project, 2026-12-08].

## Known limitations

- A source that parses but returns no host (NetBox answers with an empty result) is not an error for either setting:
  `make os-patching-report` checks that separately (a floor of collected hosts from NetBox-sourced classes).

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-08 | `ansible-config list` on ansible-core 2.21.7; `--list-hosts` with and without the setting, an unresolvable NetBox endpoint and a local static source | exit 1 with, exit 0 and a warning without |
