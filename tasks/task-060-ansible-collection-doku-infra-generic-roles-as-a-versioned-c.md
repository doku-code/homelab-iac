---
title: 'TASK-060 — Ansible collection doku.infra: generic roles as a versioned collection'
description: Generic roles move to the doku.infra collection with environment values out of defaults, tests and a release.
published: true
tags:
- task
- completed
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-060 — Ansible collection doku.infra: generic roles as a versioned collection

> **ID:** TASK-060 · **Type:** task · **Status:** completed · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [a6763fd77467](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/a6763fd774678db1d75bfe98cb540115e11a73fc/tasks/TASK-060-ansible-collection-doku-infra-generic-roles-as-a-versioned-c.md) · `tasks/TASK-060-ansible-collection-doku-infra-generic-roles-as-a-versioned-c.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-060-ansible-collection-doku-infra-generic-roles-as-a-versioned-c.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [TASK-049 — Forgejo program conventions: organization CI runners, branch protection, package and bot credentials](/tasks/task-049-forgejo-program-conventions-organization-ci-runners-branch-p)

## Goal

Configuration building blocks are reusable and versioned.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).

## Acceptance criteria

- [x] Collection `doku.infra` with the first roles whose defaults carry no DokuLab value
- [x] Tests and release published to the organization registry; installation from requirements.yml verified
- [x] homelab-iac adoption planned role by role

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
| Adoption in homelab-iac | the 12 playbooks use doku.infra; every live target runs $(COLLECTIONS_STEP) after its gate (download, SHA-256, FILES.json pinned and checked, --force reinstall, unpinned collections refused); offline equivalence test (byte-identical nfs_server files, notify compared); review-060a: 1-7 closed, minor (test reached the network) and 2 nits fixed; verified as claude-worker incl. make collections; main b4ab10f, CI green | b4ab10f | 2026-12-04 |
| Live dry run storage-01 | `ansible-playbook configure-storage.yml --check --diff` with the target's own OpenTofu inventory: ok=20 changed=1 failed=0; the one change is the apt metadata refresh (runs every time), no file or service difference under doku.infra.headless_baseline and nfs_server. guest_base: offline equivalence only (its playbook's hosts are legacy guests) | lead, check mode | 2026-12-04 |
| Former roles removed | ansible/roles/{guest_base,headless_baseline,nfs_server} deleted; tests/collection-adoption.py compares the collection with them read from 876a533; verified as claude-worker; main c31369a, CI green | c31369a | 2026-12-04 |

## Completion summary

doku.infra 0.1.0 (headless_baseline, guest_base, nfs_server) is released with a verified checksum; homelab-iac's 12 playbooks use it, every live target reinstalls the verified release first, the byte-for-byte equivalence test guards the adoption, the live check-mode run on storage-01 showed no difference, and the former roles are removed.
