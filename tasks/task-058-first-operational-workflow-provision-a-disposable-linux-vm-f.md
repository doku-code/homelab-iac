---
title: 'TASK-058 — First operational workflow: provision a disposable Linux VM from one CLI'
description: 'One command: NetBox allocation, Phase credentials, OpenTofu, Ansible, monitoring and verification of a disposable VM, then teardown.'
published: true
tags:
- task
- planned
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-058 — First operational workflow: provision a disposable Linux VM from one CLI

> **ID:** TASK-058 · **Type:** task · **Status:** planned · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-058-first-operational-workflow-provision-a-disposable-linux-vm-f.md)

## Goal

The first vertical capability of the program: a person or agent gets a verified, monitored VM in one step and can remove it.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).

## Acceptance criteria

- [ ] Command and Make target using only published SDK versions and the module tag
- [ ] Allocation from NetBox, credentials from Phase, apply and configure, monitoring target present, post-deployment checks pass
- [ ] Teardown removes the VM and its NetBox records' allocation flag; run recorded twice on pve-lab
- [ ] Windmill form calling the same versioned entry point listed as the follow-up

## Verification

Commands are fixed when the work is assigned; the release and consumer checks are run by the lead.

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| | not verified | | |

## Completion summary

_Not completed._
