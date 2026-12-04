---
id: TASK-060
title: 'Ansible collection doku.infra: generic roles as a versioned collection'
summary: Generic roles move to the doku.infra collection with environment values out of defaults, tests and a release.
type: task
status: completed
priority: medium
milestone: M018
created: 2026-12-04
updated: 2026-12-04
tags:
- program
depends_on:
- TASK-049
related:
- ARCH-dokulab-program
- ADR-021
related_decisions: []
related_implementations: []
related_tests: [tests/collection-adoption.py, tests/stage-a.py]
tests_justification: ''
verification_commands: []
evidence: []
program:
  repo: doku-automation/doku-ansible-collection
  stage: done
  agent: none
  workspace: /srv/agent-work/task-060-collection
  branch: task/task-060-collection
  pr: 'doku-ansible-collection#1, #2, #3 (merged)'
  ci: passed
  artifacts:
  - 'doku-ansible-collection release v0.1.0: doku-infra-0.1.0.tar.gz, sha256 949e3f73fc2e56e91972f50ada36df88dbb5a7472b0e770346cdd9d048b35768'
  blockers: []
  authorization: none
  workstream: Automation SDK
---

# Ansible collection doku.infra: generic roles as a versioned collection

## Goal

Configuration building blocks are reusable and versioned.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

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
