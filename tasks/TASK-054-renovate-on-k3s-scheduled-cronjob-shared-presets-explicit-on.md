---
id: TASK-054
title: 'Renovate on k3s: scheduled CronJob, shared presets, explicit onboarding, pull requests only'
summary: Renovate as a k3s CronJob (Forbid) from homelab-iac, bot token from Phase, presets in doku-platform/renovate-config, explicit onboarding, PRs only.
type: task
status: in-progress
priority: high
milestone: M017
created: 2026-12-04
updated: 2026-12-08
tags:
- program
depends_on:
- TASK-049
related:
- ARCH-dokulab-program
- ADR-021
related_decisions: []
related_implementations:
- services/renovate/cronjob.yaml
- services/renovate/config.js
- services/renovate/kustomization.yaml
- services/argocd/apps/renovate.yaml
- renovate.json
- Makefile
related_tests:
- tests/renovate.py
- tests/argocd.py
tests_justification: ''
verification_commands:
- .venv/bin/python tests/renovate.py
- .venv/bin/python tests/argocd.py
- make docs-maps && make wiki-check
evidence:
- '2026-12-07 scheduled runs observed (kubectl get jobs -n renovate): renovate-29943437, 29943677, 29943917 and 29944157 Complete in 44 to 60 s. The one failed run, renovate-29943197 of 2026-12-06 21:17Z (BackoffLimitExceeded; its log: Initialization error, Authentication failure, during the hardware maintenance), was terminal and nothing else ran in the namespace; diagnostics kept in .local/reviews/renovate-29943197/, the Job deleted with the operator''s approval of 2026-12-07.'
- '2026-12-08 lead, incident: a manual Renovate job (created 07:18:23Z by the lead while a low-memory alert for k3s-server-03 had been firing since 03:14Z, not read) ran on k3s-server-03; a node-wide OOM at 07:21:46Z killed its node process at 1.2 GB; kube-vip lost its lease and k3s exited on leader election on both remaining servers; the API was away 07:19:27Z to 07:22:08Z and recovered by itself, nothing restarted by hand. Verified from VictoriaMetrics: k3s-server-03 had 1.0 to 1.3 GB available for 14 hours (openproject-web 2.25 to 2.48 GB against a 1536Mi request), k3s-server-01 about 2.0 GB. Measures: the schedule held by hand (application automated sync off, CronJob suspended with a hold annotation); in Git: required anti-affinity to the OpenProject web pod and request 1536Mi (main 04a01ffa), limit equal to the request (this change). The hold is released after this lands, with the firing alerts and the servers available memory read first, and the first scheduled run watched. Open: the 8 GB servers have no kubelet memory reservation or eviction margin and limits add up to about 208 percent on k3s-server-03; no kubelet change while a server is away (pve-core down since 04:02Z); more memory for the server VMs is the operator decision.'
program:
  repo: Homelab/homelab-iac + doku-platform/renovate-config
  stage: operational-verification
  agent: none
  workspace: ''
  branch: ''
  pr: direct merge to main (homelab-iac has no pull-request CI); doku-platform/renovate-config#1
  ci: passed
  artifacts: []
  blockers:
  - 'the dependencies label is not created on the repositories (PRs carry no label)'
  - 'every dashboard warns "GitHub token is required for some dependencies" (lookups of GitHub-hosted actions): a read-only github.com token is the operator''s decision'
  authorization: 'granted 2026-12-04: operator''s decision (Renovate on k3s, bot identity, Phase)'
  workstream: Engineering Platform
---

# Renovate on k3s: scheduled CronJob, shared presets, explicit onboarding, pull requests only

## Goal

Every onboarded DokuLab repository receives dependency update pull requests from one centrally configured Renovate.

## Context

- Program roadmap and conventions: [DokuLab engineering program](../docs/architecture/dokulab-program.md);
  authorization: [ADR-021](../docs/decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md).

## Acceptance criteria

- [ ] `services/renovate` (CronJob, ConfigMap, ExternalSecret or equivalent from Phase, no Docker socket), Argo CD application, image pinned by digest
- [ ] `doku-platform/renovate-config`: `default.json` preset (no automerge, labels, schedule, pinDigests, lockFileMaintenance, OpenTofu registry, argocd/regex managers) and the explicit repository list
- [ ] Onboarded: homelab-iac, doku-secrets-sdk, doku-netbox-sdk, renovate-config
- [ ] One scheduled run observed; at least one real update pull request opened in Forgejo; no merge performed by Renovate
- [ ] Offline test for the manifests (`tests/renovate.py`)

## Verification

Commands are fixed when the work is assigned; the release and consumer checks are run by the lead.

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| `tests/renovate.py` | CronJob (Forbid, no retry, no automount, digest pin, token only from the Secret), `config.js` (repositories, onboarding, host rules, no secret), Argo CD application, Make guards, `renovate.json` (OpenTofu/legacy roots from the lock files, annotated Ansible pins), no automerge | `make renovate-check` | pass (2026-12-04, worker clone) |
| `tests/argocd.py` | the new application and its namespace in the `platform` project | `make argocd-check` | pass (2026-12-04, worker clone) |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Independent review (review-054) | 1 blocking (shared module and its consumer would get a provider bump breaking pve-lab-k3s), 3 should-fix, 3 nits; fixed in 5def9ca, e4456a0 and presets d390168, b9dc588 except the branch-protection item (lead, blocker) | review report | 2026-12-04 |
| Lead verification (integration commit, run as claude-worker) | tests/renovate.py, argocd, program-board pass; full offline suite pass (tailscale-routers and vm-profiles run in the lead worktree: pass); `harness check` 0 errors; presets `validate.sh`: 3 files validated | integrate/task-054 | 2026-12-04 |
| Image digest of `ghcr.io/renovatebot/renovate:45.14.1` | `sha256:31c4c39e…7a7` (OCI index, amd64 and arm64), image user 12021 | ghcr.io manifest, body hashed locally | 2026-12-04 |
| `renovate-config-validator --strict` (45.14.1) | pass: `services/renovate/config.js` (global, synthetic token), `renovate.json` (`--no-global`) | worker run | 2026-12-04 |
| Regex manager on the annotated Ansible pins (Renovate 45.14.1 code) | 6 dependencies extracted: k3s (2 files), OpenTofu, Traefik, cloudflared, Authentik | worker run | 2026-12-04 |
| Offline tests | `tests/renovate.py`, `tests/argocd.py`, role tests (k3s-cluster, edge, authentik, deploy-runner) pass | worker run | 2026-12-04 |
| Scheduled run, real pull request, no merge | not verified (needs the bot token and the cluster; lead) | | |
| Deployment | `make renovate-deploy RENOVATE_DEPLOY_APPROVED=yes`: Secret renovate-token from /renovate, Argo CD application renovate Synced, CronJob `17 */4 * * *` America/Toronto | applied | 2026-12-04 |
| First run (manual Job renovate-manual-1796399065) | succeeded; 4 repositories processed (homelab-iac, doku-secrets-sdk, doku-netbox-sdk, renovate-config), each already onboarded (renovate.json present); a Dependency Dashboard issue opened by doku-renovate in each; homelab-iac lists about 20 updates awaiting the schedule (image pins, Helm windmill, Ansible collections, forgejo checkout action, bpg/proxmox for the new roots); legacy roots not listed (disabled by rule); warnings: no GITHUB_COM_TOKEN (github.com lookups skipped), netbox.netbox galaxy lookup no-result | no PR yet (outside the schedule window) | 2026-12-04 |
| Genuine pull request | dashboard request on doku-secrets-sdk (pin-dependencies), manual run renovate-manual-1796400051: doku-renovate opened doku-secrets-sdk#3 (pins build 1.6.1, pytest 9.2.0, ruff 0.17.6 in the test extra), PR CI green; reviewed and merged by the lead (no automerge) | merged, main 2895b91 | 2026-12-04 |
| Homepage | Renovate card: last run renovate-manual-1796399065 succeeded, not late (metrics snapshot) | live | 2026-12-04 |
| Presets v1.1.0 | the python-sdk library rule matched only the pep621 manager, but Renovate 45 extracts the SDKs' pyproject.toml with the poetry manager (extraction stats of renovate-manual-1796400051), and the SDKs extended only the default preset: renovate-config#3 (rule matches the file for both managers; python-sdk pins the default at v1.1.0; validate.sh strict ok), tag v1.1.0; doku-secrets-sdk#4, doku-netbox-sdk#4, doku-plane-sdk#2 extend `:python-sdk#v1.1.0` (CI green, merged); homelab-iac on #v1.1.0 and doku-plane-sdk onboarded (1dd8f1a, CI green, ConfigMap live). Run renovate-manual-1796404152: no pending branch on the SDKs, `PyYAML >=6.0`, `pytest >=8`, `build >=1.2` kept as ranges (before: proposed `==` pins); doku-plane-sdk has its dashboard | renovate-config v1.1.0, 1dd8f1a | 2026-12-04 |
| Records pass (TASK-114) | workspace and branch cleared: the work is on main (a0c71328, 1dd8f1ab) | git log | 2026-12-07 |

## Completion summary

_Not completed._
