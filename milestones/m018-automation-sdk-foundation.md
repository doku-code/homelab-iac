---
title: M018 — Automation SDK foundation
description: 'Program M03: independently versioned secrets and NetBox SDKs, reusable OpenTofu modules, an Ansible collection, a reusable automation runtime and a deployment engine.'
published: true
tags:
- milestone
- active
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# M018 — Automation SDK foundation

> **ID:** M018 · **Type:** milestone · **Status:** active · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [0c6fbecd6cfc](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/0c6fbecd6cfc4b9036d54b04510f19ef9bd6694c/milestones/M018-automation-sdk-foundation.md) · `milestones/M018-automation-sdk-foundation.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M018-automation-sdk-foundation.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [TASK-050 — doku-secrets-sdk v0.1.0: the secret-store client as a package](/tasks/task-050-doku-secrets-sdk-v0-1-0-the-secret-store-client-as-a-package) · [TASK-052 — doku-netbox-sdk v0.1.0: inventory, IPAM and reconciliation as a package](/tasks/task-052-doku-netbox-sdk-v0-1-0-inventory-ipam-and-reconciliation-as) · [TASK-057 — doku-tofu-modules: the headless-vm OpenTofu module as a versioned Git-tagged module](/tasks/task-057-doku-tofu-modules-the-headless-vm-opentofu-module-as-a-versi) · [TASK-060 — Ansible collection doku.infra: generic roles as a versioned collection](/tasks/task-060-ansible-collection-doku-infra-generic-roles-as-a-versioned-c) · [TASK-061 — doku-netbox v0.2.0: disposable leases and plan-file allocation checks](/tasks/task-061-doku-netbox-v0-2-0-disposable-leases-and-plan-file-allocatio) · [TASK-063 — doku-plane 0.2.0: orchestration capabilities of the Plane SDK](/tasks/task-063-doku-plane-0-2-0-orchestration-capabilities-of-the-plane-sdk) · [M016 — Engineering orchestration and the modular platform program](/milestones/m016-engineering-orchestration-and-the-modular-platform-program)

## Objective

Program M03: independently versioned secrets and NetBox SDKs, reusable OpenTofu modules, an Ansible collection, a reusable automation runtime and a deployment engine.

## Scope

In scope: the tasks listed in the frontmatter; details, waves and dependencies in the
[program roadmap](/docs/architecture/dokulab-program).

## Expected deliverables

- See the program registry.

## Dependencies

- M016

## Acceptance criteria

- [ ] doku-secrets and doku-netbox released and installed from the registry
- [ ] headless-vm module tagged and consumed with a no-change plan
- [ ] doku.infra collection released
- [ ] Runtime and deployment engine scoped in tasks once the first workflow shows their shape

## Verification evidence

| Criterion | Command / check | Result | Date |
|-----------|-----------------|--------|------|
| | | not verified | |

## Completion summary

_Not completed._
