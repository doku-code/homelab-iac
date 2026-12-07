---
id: TASK-119
title: 'Merge gate without public registries at run time: provider and module mirror on the workstation'
summary: 'The gate''s OpenTofu and Terraform inits fetch providers and a module from public registries on every run; a local, checksum-verified mirror removes that dependency'
type: task
status: planned
priority: high
milestone: M024
created: 2026-12-07
updated: 2026-12-07
tags:
- ci
- merge-gate
- workstation
- supply-chain
depends_on: []
related:
- TASK-079
- TASK-118
- TASK-112
related_decisions: []
related_implementations: []
related_tests: []
tests_justification: ''
verification_commands: []
evidence: []
program:
  repo: homelab-iac
  stage: planned
  agent: none
  workspace: ''
  branch: ''
  pr: ''
  ci: none
  artifacts: []
  blockers: []
  authorization: 'granted 2026-12-07: discovered work registered at the lead''s request under ADR-021 (routine engineering); approval boundaries unchanged: a mirror holds only public artifacts already pinned by lock files; no credential in it'
  workstream: Engineering Platform
---

<!--
Task: the operational unit that guides an agent through one implementation step.
Create when: work spans a session boundary or needs explicit verification evidence.
Status vocabulary: planned | in-progress | blocked | completed | cancelled.
Rules:
- Never mark completed without evidence (command output, test result, commit).
- If a command failed, record the failure. If nothing was verified, write "not verified".
- Keep summaries proportional: a small task needs two factual sentences, not a log.
- A feature or fix ships with its tests in the project's test framework, written in this task and listed in
  `related_tests`. If no test is possible, say why in `tests_justification`; `harness check` refuses a completed
  task that has implementation paths but neither.
-->

# Merge gate without public registries at run time: provider and module mirror on the workstation

## Goal

The merge gate on the workstation reaches public registries while it validates: on 2026-12-07 the lead
saw a gate step fail because registry.opentofu.org answered slowly. A gate result must depend on the candidate, not
on a third party's latency. The providers and modules the steps need come from a local source on the workstation that
is verified against the same checksums as today, and the gate still fails when a lock file and the artifact disagree.

## Context

What the repository shows (read 2026-12-07, base `lead-base` of `.op3-base7.bundle`):

- The gate runs every `run:` step of `.forgejo/workflows/validate.yml` (`scripts/merge-gate.sh`,
  `scripts/merge-gate-steps.py`), except the reviewed tool installations in `SKIPS` (terraform, tofu, gitleaks,
  docker-compose, kubectl come from the `agent_worker` role's verified copies). Its steps unit may reach the public
  Internet, the resolvers 1.1.1.1 and 9.9.9.9, and `git.doku-lab.net` (`merge-gate-steps.py`, the unit's network
  policy).
- Provider downloads on every run, each into a fresh `mktemp -d` data directory:
  - the step "Validate Terraform formatting and configuration": `terraform init -backend=false -lockfile=readonly`
    for 11 legacy roots, `registry.terraform.io/bpg/proxmox` (11 lock files), one plugin cache per step
    (`TF_PLUGIN_CACHE_DIR`, 106 s to 19 s measured in TASK-112) that is removed at the end of the step;
  - the offline Make checks, each `tofu init -backend=false -lockfile=readonly` in a temporary `TF_DATA_DIR`:
    `mgmt-check`, `deploy-runner-check` (with a per-root plugin cache, `TOFU_CHECK_CACHE`), `ci-runner-check`,
    `k3s-cluster-check`, and the checks of the phase, storage, postgresql, observability, dns, edge,
    home-assistant, media, vaultwarden and authentik roots (Makefile lines with `init -backend=false`):
    `registry.opentofu.org/bpg/proxmox` (19 lock files);
  - the step "Validate OpenTofu root terraform/stacks/disposable-vm offline": `tofu init` also fetches the module
    tag of `doku-tofu-modules` from Forgejo anonymously.
- Other downloads at run time: `make setup-controller` (pip from PyPI for `requirements-controller.txt`; the DokuLab
  index on `git.doku-lab.net` with `--require-hashes` for `requirements-doku.txt`) and `make collections` (the
  `doku.infra` release asset, SHA-256 checked against `ansible/requirements.yml`). Hashes already pin the DokuLab
  packages and the collection; the controller requirements are not hash-pinned (to verify).
- Checksums that must stay: every `.terraform.lock.hcl` (`-lockfile=readonly`: init fails when the provider's hash is
  not listed), the module's tag, `--require-hashes`, the collection's SHA-256.
- Related: TASK-079 (CI runtime images and caching on the Forgejo runners: the same problem for CI, not for the
  gate), TASK-118 (the gate's execution budget and repeated work), TASK-112 (gate reports: step durations show the
  cost of downloads).

Not known, to be read live by the lead (workstation, read only):

- which step failed on 2026-12-07 and its message (the gate report under the lead's `.local`), and how often the
  registries were slow in the gate reports of the last days (step durations of the init-heavy steps);
- whether an OpenTofu/Terraform plugin cache or provider mirror already exists on the workstation for the lead's
  own runs (`~/.terraformrc`, `~/.tofurc`, `TF_PLUGIN_CACHE_DIR` in the lead's environment) and how large the
  `bpg/proxmox` versions in use are;
- whether the steps unit's sandbox can read a root-owned path such as `/opt/dokulab-gate/providers` (the role
  already installs tools under root-owned paths).

## Acceptance criteria

- [ ] every step of the gate that downloads at run time is listed with what it downloads, from where and its cost (from the gate reports)
- [ ] providers come from a local mirror (`tofu providers mirror` / `terraform providers mirror`, or a filesystem mirror in a CLI configuration the gate sets) installed by the `agent_worker` role, read-only to the steps unit, for exactly the versions the lock files name
- [ ] the lock files stay `-lockfile=readonly` and every provider is still checked against them: a mirror entry that does not match fails the step (tested with a tampered archive)
- [ ] the module of `doku-tofu-modules` and the pip and collection downloads are either served locally with their existing hashes or stated as the remaining run-time dependencies, with the reason
- [ ] a version bump by Renovate updates the mirror through the role, not by hand; a missing version fails with a message naming the role's command
- [ ] the gate passes with the public registries unreachable from the steps unit (a test run with them blocked), and its duration before and after is recorded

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
