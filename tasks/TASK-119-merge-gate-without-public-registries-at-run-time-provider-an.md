---
id: TASK-119
title: 'Merge gate without public registries at run time: provider and module mirror on the workstation'
summary: 'The gate''s OpenTofu and Terraform inits fetch providers and a module from public registries on every run; a local, checksum-verified mirror removes that dependency'
type: task
status: in-progress
priority: high
milestone: M024
created: 2026-12-07
updated: 2026-12-08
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
related_implementations:
- scripts/merge-gate-steps.py
- scripts/merge-gate.sh
- ansible/roles/agent_worker/tasks/merge_gate_providers.yml
- ansible/roles/agent_worker/tasks/merge_gate.yml
- ansible/roles/agent_worker/defaults/main.yml
- Makefile
related_tests:
- tests/merge-gate.py
- tests/agent-worker.py
- tests/collection-adoption.py
tests_justification: ''
verification_commands:
- .venv/bin/python tests/merge-gate.py
- .venv/bin/python tests/agent-worker.py
- .venv/bin/python tests/collection-adoption.py
evidence:
- '2026-12-08 05:18Z: role applied from the reviewed candidate tree on mgmt-control-01 (check mode first: only the mirror''s directories and its configuration; then rc=0, ok=79 changed=3): /opt/merge-gate-tools/providers holds two root-owned zips (bpg/proxmox 0.112.0 for each registry host), each checked against the registry''s published SHA-256 and the lock files'' zh; providers.tfrc is a filesystem mirror without direct; merge-gate-steps.py --check-providers on the candidate names both providers from the mirror (20 and 11 lock files). Review round 3: mergeable. Not yet observed: a gate run that installs providers from the mirror only (this candidate''s own gate is the first)'
- '2026-12-08 lead: the first Forgejo Validate run with the provider check (main 29defb3b) FAILED although the gate passed: tests/merge-gate.py check_providers read this checkout through the parser''s isolated git (no global configuration, so no safe.directory) and the CI checkout belongs to another uid (rev-parse exit 128). Reproduced locally as another uid on a read-only bind; fixed by reading a copy of the tracked lock files (0321f141); Validate succeeded on main 0a67f135. The first gate on the mirror: ''providers: the mirror in /opt/merge-gate-tools/providers only'', pass in 2085 s.'
- '2026-12-08 13:44Z: a gate run failed at the step Test Tailscale router profiles: its terraform init asked registry.terraform.io (4 attempts, deadline exceeded) because the test runs terraform with a cleaned environment that dropped TF_CLI_CONFIG_FILE, so the mirror was not used. Fixed in tests/tailscale-routers.py (the variable is passed through when set: 4 s with the mirror and no registry request, 13 s without). OPEN: other tests that run terraform init with a cleaned environment were not checked one by one; the gate still depends on the registry wherever one of them drops the variable.'
program:
  repo: homelab-iac
  stage: operational-verification
  agent: worker session claude-opus-5-5 medium
  workspace: /srv/agent-work/task-113-publish-trust/.claude/worktrees/t119
  branch: task/task-119-provider-mirror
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

## Findings and design (2026-12-08, worker)

**Hash question.** No lock file needs to change. A filesystem mirror in the packed layout (the registry's own zip) is
checked against `zh:` (the zip's SHA-256) and `h1:` (its contents), and one match suffices (OpenTofu 1.13 and
Terraform dependency-lock documentation). Each of the 31 tracked lock files (20 registry.opentofu.org, 11
registry.terraform.io, all bpg/proxmox 0.112.0) holds the linux_amd64 zip's `zh:1fa5fb40…` (the 14 `zh:` hashes are
the same in both kinds) and its `h1:K8Nu…`. Both registries point at the same GitHub release zip.

**Design.** `scripts/merge-gate-steps.py --provider-locks` reads the lock files as data (only the two registries,
plain names and versions, their `zh:` hashes); the `agent_worker` role (`tasks/merge_gate_providers.yml`) runs it on
the controller over main (`refs/heads/main` of the checkout it runs from, not a variable) and the candidate roots of
a bump (`agent_gate_provider_candidate_roots`, read at `HEAD`; only versions of main's providers, or of one
`agent_gate_provider_allow` names, at most two new versions per provider over all of them; main's `zh:` alone for
main's versions; git isolated as the gate's), so the version list is derived from the lock files when the role is applied and cannot drift; it asks each registry's download API for the
zip, requires the published SHA-256 to be one of the lock files' `zh:` hashes, downloads it with `get_url` checked
against that sum into `/opt/merge-gate-tools/providers` (root-owned), removes every zip no lock file names and writes
`providers.tfrc` (filesystem mirror, no `direct`). `scripts/merge-gate.sh` (main's executor), with
`MERGE_GATE_TOOLS` set, runs `--check-providers` on the candidate before any step (a version the mirror lacks fails
naming `make agent-worker-configure`) and exports `TF_CLI_CONFIG_FILE` to that file. A candidate cannot change the
mirror or another run's configuration; it can override the configuration for its own run only, still under
`-lockfile=readonly` against its own lock file. Guide: engineering orchestration, "The gate's provider mirror".

**Run-time downloads of the gate** (durations from the 19 gate reports of 2026-12-07, min / median / max, with CPU
waiting; measured alone where stated):

| Step | Downloads | From | Cost | After this task |
|---|---|---|---|---|
| Validate Terraform formatting and configuration | bpg/proxmox for 11 legacy roots | registry.terraform.io, GitHub releases | in the step's time | mirror |
| offline Make checks (ci-runner, deploy-runner, k3s, phase, storage, postgresql, observability, dns, edge, home-assistant, media, pve-media, vaultwarden, authentik, mgmt) | bpg/proxmox per root | registry.opentofu.org, GitHub releases | ci-runner roots 228 / 304 / 604 s, failed once after 571 s (slow registry); phase 55 / 102 / 315; media 49 / 82 / 178; k3s 49 / 56 / 101; postgresql 34 / 43 / 64; pve-media 21 / 38 / 71; vaultwarden 27 / 32 / 39. Alone: `make ci-runner-check` 380.9 s from the registry, 238.2 s from a mirror; `make vaultwarden-check` 11.5 s vs 5.4 s | mirror |
| Validate OpenTofu root terraform/stacks/disposable-vm offline (and the ci-runner pool root) | `doku-tofu-modules` tag | git.doku-lab.net (on site) | small | stays: on site, tag-pinned |
| Rebuild controller environment: pip | requirements-controller.txt | PyPI | 117 / 148 / 243 s (pip) | stays: not hash-pinned, so a local wheelhouse needs hashes first |
| Rebuild controller environment: third-party collections | 7 collections of collections/requirements.yml | galaxy.ansible.com | failed a full gate run on 2026-12-08 after 140 s (connection reset while downloading infisical-vault-1.2.3.tar.gz) | stays, retried: `make third-party-collections`, 3 attempts 15 s apart |
| Rebuild controller environment: `make collections` | doku.infra release asset | git.doku-lab.net (on site) | small | stays: SHA-256 and FILES.json pinned |

**Galaxy: retry vs local.** Implemented the retry (small). Serving the collections from the tools directory is
proposed, not implemented: `collections/requirements.yml` carries no checksum (ansible-galaxy checks signatures, not
a sha256 field), so the role would have to derive the versions from that file at apply time as for the providers,
read each artifact's SHA-256 from the Galaxy v3 API, download into `/opt/merge-gate-tools/collections`, and
merge-gate.sh would put that tree where `make setup-controller` installs (`$HOME/.ansible/collections` of the run),
plus tests: about the size of the provider mirror.

**infisical.vault is still used.** Its `login` and `read_secrets` modules are called by
`ansible/playbooks/configure-forgejo-runner-migration.yml`, `configure-windmill.yml`, `deploy-monitoring.yml` and
`ansible/roles/tailscale_subnet_router/tasks/register.yml` (`tests/tailscale-routers.py` asserts on them), and the
gate's ansible syntax step needs the collection to resolve those names. Removing it means retiring or porting those
paths to Phase first: not a one-line change.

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
.venv/bin/python tests/merge-gate.py
.venv/bin/python tests/agent-worker.py
.venv/bin/python tests/collection-adoption.py
make agent-worker-configure AGENT_WORKER_CONFIGURE_APPROVED=yes AGENT_WORKER_ARGS=--check   # the lead, live
```

## Tests

Tests added or updated for this change (paths also listed in `related_tests`):

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| tests/merge-gate.py | the lock reader and its refusals (other registry, odd name or version, no zh, unreadable, symlinked, over 1 MB, under a dot directory, indented or unclosed block; a pathological file read in under 2 s), the mirror check (missing version, tampered, writable or symlinked zip, writable directory, symlinked, writable or different configuration), control characters stripped from printed paths (check_providers); the role's list (check_provider_roots): main read at refs/heads/main whatever is checked out, committed trees only, an inherited GIT_DIR, object directory or GIT_CONFIG_* changes nothing, main's providers only, --allow-provider admits exactly the named one, at most 2 new versions per provider over all candidate roots, main's zh: kept for main's versions, through the CLI with main's commit printed; a pathological file just under 1 MB scanned to its end within 2 s (check_providers); the role's tasks compared as YAML, not run (check_role_providers); the gate's export and pre-check through lead-integrate.sh (check_tool_verification) | `.venv/bin/python tests/merge-gate.py` | pass |
| tests/agent-worker.py | a static check: the provider tasks file is among the role files whose guards and paths it reads; it runs no task | `.venv/bin/python tests/agent-worker.py` | pass |
| tests/collection-adoption.py | the Galaxy install retried (stub failing 0, 2, 3, 9 times); a GALAXY_INSTALL_ATTEMPTS that is not a whole number from 1 fails at once | `.venv/bin/python tests/collection-adoption.py` | pass |

The role's provider tasks (discovery, download, the `zh:` assertion, the prune) are run by no automated test: only by
the throwaway playbook of the evidence below and, for the list, the API-path check and the parser call, a throwaway
localhost playbook of round 2. The live `--check` apply is their real proof.

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| hash question: packed mirror vs lock files | `tofu`/`terraform init -lockfile=readonly` from a mirror-only configuration: phase 10.2 s → 1.3 s, cloud-image-vm 8.0 s → 1.1 s; tampered zip rc=1 "doesn't match any of the checksums previously recorded in the dependency lock file" | worker, temporary mirror | 2026-12-08 |
| role exercised against a temporary directory (owner/group lines removed, run as the worker) | both zips downloaded, sha256 1fa5fb40…; a stale 0.111.0 zip removed; second run changed=0; `check_providers` on the result: no problem | throwaway playbook | 2026-12-08 |
| init-heavy Make check from the role-built mirror | `make vaultwarden-check` with a fresh data directory: 5.4 s (registry 11.5 s); tampered zip: rc=2 in 0.7 s | worker | 2026-12-08 |
| `.venv/bin/python tests/merge-gate.py` | `merge gate: parser, tools, gate, integration, pre-push hook, role and default goal ok (2 jobs)` (887 s) | 752c549d50 | 2026-12-08 |
| `.venv/bin/python tests/agent-worker.py` | `agent-worker: ok` | fea34c2d30 | 2026-12-08 |
| `.venv/bin/python tests/collection-adoption.py` | PASS (the Galaxy install retried) | 8f360567bd | 2026-12-08 |
| review round 2 (findings 1-10 of the security review) | 1-4, 6-10 fixed, 5 corrected in this table; `tests/merge-gate.py` `merge gate: parser, tools, gate, integration, pre-push hook, role and default goal ok (2 jobs)`; `tests/agent-worker.py` ok; `tests/collection-adoption.py` PASS; a throwaway localhost playbook ran the role's list, API-path and assert tasks: 2 providers read, providers.v1 `https://…`, `//…`, `@…` refused | e7bbcb7831, 292af91596 | 2026-12-08 |
| review round 3 (findings 1-6 of the second review) | all fixed; `tests/merge-gate.py` `merge gate: parser, tools, gate, integration, pre-push hook, role and default goal ok (2 jobs)` and `tests/agent-worker.py` pass; undoing the git isolation or reading main from HEAD fails check_provider_roots (monkeypatched, throwaway); a throwaway localhost playbook ran the role's refusal, list and collect tasks: the argv renders with a candidate root and `--allow-provider=…`, the former variable is refused | df95766e17 | 2026-12-08 |
| live: role applied, gate with the registries blocked, durations before and after | not verified (the lead's) | | |

## Completion summary

_Not completed._
