---
title: 'TASK-054 — Renovate on k3s: scheduled CronJob, shared presets, explicit onboarding, pull requests only'
description: Renovate as a k3s CronJob (Forbid) from homelab-iac, bot token from Phase, presets in doku-platform/renovate-config, explicit onboarding, PRs only.
published: true
tags:
- task
- in-progress
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-054 — Renovate on k3s: scheduled CronJob, shared presets, explicit onboarding, pull requests only

> **ID:** TASK-054 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [9d2ad357bb91](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/9d2ad357bb9166d2de20370bae6d851b61457b4f/tasks/TASK-054-renovate-on-k3s-scheduled-cronjob-shared-presets-explicit-on.md) · `tasks/TASK-054-renovate-on-k3s-scheduled-cronjob-shared-presets-explicit-on.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-054-renovate-on-k3s-scheduled-cronjob-shared-presets-explicit-on.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [TASK-049 — Forgejo program conventions: organization CI runners, branch protection, package and bot credentials](/tasks/task-049-forgejo-program-conventions-organization-ci-runners-branch-p)

## Goal

Every onboarded DokuLab repository receives dependency update pull requests from one centrally configured Renovate.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).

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

## Completion summary

_Not completed._
