---
title: 'TASK-060 — Ansible collection doku.infra: generic roles as a versioned collection'
description: Generic roles move to the doku.infra collection with environment values out of defaults, tests and a release.
published: true
tags:
- task
- in-progress
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-060 — Ansible collection doku.infra: generic roles as a versioned collection

> **ID:** TASK-060 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · [Source](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-060-ansible-collection-doku-infra-generic-roles-as-a-versioned-c.md)

## Goal

Configuration building blocks are reusable and versioned.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).

## Acceptance criteria

- [ ] Collection `doku.infra` with the first roles whose defaults carry no DokuLab value
- [ ] Tests and release published to the organization registry; installation from requirements.yml verified
- [ ] homelab-iac adoption planned role by role

## Verification

Commands are fixed when the work is assigned; the release and consumer checks are run by the lead.

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| | | | not run |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Implementation, review, release | collection doku.infra 0.1.0 (headless_baseline, guest_base, nfs_server). Independent review: 2 blockers (empty client list exported to everyone; changed template headers would restart nftables on storage-01 at adoption), 4 should-fix, 3 nits; all fixed: client-list assert (empty, blank, wildcard, catch-all refused), header variables with homelab-iac's exact text (fixtures byte-identical to homelab-iac's templates, compared by the lead), read-only verify job and separate write job, hash-locked dependencies, behaviour tests in CI. Verified as claude-worker: lint, sanity, syntax, policy, behaviour (12), verify-install. Release: two runs failed at the artifact hand-off (upstream upload-artifact v4 refuses Forgejo; the fork's release tags are mirrors), fixed by pinning the fork's GHES-check-disabled commits; nothing was published before, so v0.1.0 was re-created on 3fc7734. Third run: verify and release success; asset checksum printed by verify, checked by release and by the lead after download | doku-ansible-collection v0.1.0 | 2026-12-04 |
| | not verified | | |

## Completion summary

_Not completed._
