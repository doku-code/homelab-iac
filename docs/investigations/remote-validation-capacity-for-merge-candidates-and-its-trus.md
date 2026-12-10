---
title: Remote validation capacity for merge candidates and its trust model
description: Can the merge gate's heavy steps run on the Forgejo runners or a dedicated guest with evidence bound to candidate, gate and tools? Options, trust, costs; recommends a guest (TASK-118)
published: true
tags:
- investigation
- current
- ci
- merge-gate
- runners
- security
- performance
editor: markdown
date: '2026-12-09T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# Remote validation capacity for merge candidates and its trust model

> **ID:** INV-remote-validation-capacity-for-merge-candidates-and-its-trus · **Type:** investigation · **Status:** current · **Updated:** 2026-12-09 · **Source:** Homelab/homelab-iac · commit [8d051ee3e526](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/8d051ee3e5263dcc6cb98cd610ca45dda8f320c6/docs/investigations/remote-validation-capacity-for-merge-candidates-and-its-trus.md) · `docs/investigations/remote-validation-capacity-for-merge-candidates-and-its-trus.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/remote-validation-capacity-for-merge-candidates-and-its-trus.md)
>
> **Related:** [M024 — CI/CD performance: runner pool, runtime images, caching, workflow architecture and observability](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M024-ci-cd-performance-runner-pool-runtime-images-caching-workflo.md) · [ADR-025: CI execution architecture](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general) · [ADR-028 — Package and image publication credentials live in Phase and are used from the workstation](/docs/decisions/adr-028-package-and-image-publication-credentials-live-in-phase-and) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [CI runners: the pool, the publication process, rebuild and capacity expansion](/docs/guides/ci-runners) · [CI/CD baseline and runner topology (2026-12-04)](/docs/investigations/ci-cd-baseline-and-runner-topology-2026-12-04) · [Forgejo 17.0.1: which workflow files Actions reads](/docs/reference/external/forgejo-17-0-1-which-workflow-files-actions-reads) · [Forgejo Actions 17: runs, jobs and tasks for CI metrics](/docs/reference/external/forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric) · [TASK-118 — Merge-gate execution budget on the workstation, redundant validation and remote validation capacity](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-118-merge-gate-execution-budget-on-the-workstation-redundant-val.md) · [TASK-112 — CI performance reporting, history in VictoriaMetrics and regression detection across the repositories](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-112-ci-performance-reporting-history-in-victoriametrics-and-regr.md) · [TASK-113 — Publication trust and supply chain: SDK releases on a trusted runner, CI image rebuilt and pinned by digest, safe install instructions, wiki readers not administrators](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-113-publication-trust-and-supply-chain-sdk-releases-on-a-trusted.md) · [TASK-064 — Enforced pre-merge validation of homelab-iac merge candidates](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-064-enforced-pre-merge-validation-of-homelab-iac-merge-candidate.md) · [TASK-080 — Workflow architecture: parallel jobs, superseded runs, merge-gate evidence reuse, reusable conventions for repositories](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-080-workflow-architecture-parallel-jobs-superseded-runs-merge-ga.md)

## Question

The merge gate saturated the workstation on 2026-12-07 ([TASK-118](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-118-merge-gate-execution-budget-on-the-workstation-redundant-val.md),
[M024](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M024-ci-cd-performance-runner-pool-runtime-images-caching-workflo.md)). The operator's directive
asks whether expensive candidate validation can run on isolated capacity, the existing Forgejo runners first, while
five things stay separate: candidate-controlled execution, trusted validation evidence, merge authorization,
publication credentials and privileged operations. The evidence must be authenticated and bound to the exact
candidate, the trusted configuration and the tool versions, and a candidate must never approve itself.

## Method

This is a reading only, on 2026-12-07: no test was run and nothing live was touched. It is based on:

- **The lead's execution audit of TASK-118** (2026-12-07, not in Git), cited below as "audit" with its section.
  The cost figures come from it.
- **The gate:** `scripts/lead-integrate.sh`, `merge-gate.sh`, `merge-gate-steps.py`, `.githooks/pre-push` and the
  workflows.
- **The runners:** `configure-ci-runner.yml`, the `forgejo_runner` role, the pool root, the ci-base Dockerfile,
  [ci-runners](/docs/guides/ci-runners), [ADR-025](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general)
  and [ADR-028](/docs/decisions/adr-028-package-and-image-publication-credentials-live-in-phase-and).
- **The baseline:** [CI baseline](/docs/investigations/ci-cd-baseline-and-runner-topology-2026-12-04).
- **Forgejo v17.0.1**, from its documentation and source at codeberg.org (tag `v17.0.1`).

Every statement about Forgejo carries one of these marks:

| Mark | Source |
|---|---|
| **\[docs\]** | forgejo.org/docs/v17.0 |
| **\[source\]** | the Forgejo code at v17.0.1, with the file named |
| **\[live-read\]** | already observed live in an earlier reference |
| **\[verify live\]** | not established; for the lead to check |

## Findings

### 1. Today's model

| Element | What it is | Source |
|---|---|---|
| Units | Two transient units run as `claude-gate`, started by `sudo -n systemd-run --wait --pipe --collect`. **checks** (14 s) uses `PrivateNetwork=yes` and runs no candidate code: it is the gitleaks scan of a bare copy with main's ignore list. **steps** (about 1085 s wall and 1.5–1.7 CPU-hours) runs main's plan of the candidate's workflows. The steps unit's sandbox: `ProtectSystem=strict`, `ProtectHome`, `PrivatePIDs`, `IPAddressDeny` for this host and the site, `MemoryHigh` 6G, `MemoryMax` 8G and `RuntimeMaxSec` 2h, plus the interim drop-in `CPUQuota=500%`. A second steps unit runs the candidate's executor when a gate path changed. | lead-integrate.sh `run_unit` (gate_argv :753), attempt loop :906; audit F1, 7 |
| What the lead observes itself | The unit's exit status and the manager's summary (`Memory peak`, on systemd-run's stderr, not the unit's). The merge, its sha, tree and base, computed in its own worktree. The plan, derived by main's parser. The code copy's owner and modes (`stat`/`find`). The stray scans as root before and after each unit. The maps patch, checked against `git apply`. | lead-integrate.sh `run_unit`, `copy_gate`, `gate_idle`, `apply_maps_patch` |
| What it reads from unit output (forgeable by a step, so guarded) | `CHECKS-PASS` and `PASS` lines, each required exactly once with this exact sha, tree, base, `plan=lead` and `tools=verified`. The skipped-case lines, which must add up to `cases_skipped`. `MAPS-STALE` with the patch lines. The timing line. The exit status alone decides pass or fail; a forged second result line refuses the run. | `only_result`, `check_pass`, `collect_skipped` |
| What the stamp binds | `.local/merge-gate/<sha>.ok`: sha, tree, ref, source, base, date, both result lines, gate-change notes, plan notes, scan exceptions, skipped cases, network limit, environment overrides, maps stat. It does **not** bind a hash of the gate code, plan, harness or tools, nor the unit properties. | lead-integrate.sh:944-965; audit 6 |
| What the pre-push hook binds | A push to `main` needs `<sha>.ok` with `tree=` equal to the pushed tree. `--no-verify` skips it (advisory), and `MERGE_GATE_BYPASS` skips it with a log line. | .githooks/pre-push:17-41 |
| What CI on main re-checks | The push to `main` runs `validate.yml` and `harness-docs-validate.yml`, both `runs-on: homelab-iac`, with the workflows of the merged commit. Live, the `homelab-iac` label is served by **ci-runner-01**, the only runner: it also holds the organization registrations reachable by fork pull requests (`doku-ci`, `doku-platform-ci`) and the private repositories. Git places the label on ci-runner-02, which is not deployed (TASK-078 blocked). CI is the backstop after the merge, never a gate. | validate.yml:3-12; the lead's live read of 2026-12-07 about 21:41Z (Forgejo's runner list; 192.168.0.34 does not answer); configure-ci-runner.yml for the intended placement |

Today **no candidate code ever reaches Forgejo before the merge**: workers never push, and the lead gates bundles
locally. Every remote option below changes that, and that change is the main subject of the trust analysis.

### 2. Capacity

**Correction of 2026-12-07 (the lead's live read at about 21:41Z):** the first version of this section treated ci-runner-02
as running. It does not exist: 192.168.0.34 does not answer, and Forgejo lists exactly one runner per organization,
all on ci-runner-01 (`ci-runner-01-doku-automation` with `doku-ci`, `ci-runner-01-doku-platform` with
`doku-platform-ci`) plus homelab-iac's. Git's configuration (TASK-078, merged, blocked on the operator's decisions)
describes the intended placement, not the live one.

| Runner | Host | Size, slots, per job | Isolation | Network reach of a job | What its jobs see |
|---|---|---|---|---|---|
| ci-runner-01 (VM 303, .33), **the only CI runner live** | pve-compute | 4 vCPU, 6 GiB. Slots: 2 on 2026-12-04 (baseline); 3 by TASK-078's formula if that configuration is applied (\[verify live\]). Per job, by that configuration: 2 CPU, 2 GiB, 4096 pids, 1 h | Rootful Podman, non-privileged containers; one image store for every registration. Whether the running configuration is TASK-078's (`ci-jobs.slice`, digest-pinned labels, socket only for `publish`) or the earlier one, in which any validation job could mount the Podman socket (baseline): \[verify live\] | LAN unrestricted (the egress filter would cover only pool hosts) | Every registration: homelab-iac (public, fork pull requests), doku-automation and doku-platform (fork pull requests), the private Homelab repositories, and the publication label when it is on. So every secret of homelab-iac, including `REGISTRY_PUBLISH_*` \[docs, source\], the organizations' secrets (\[verify live\]) and a task token that writes its own repository (§3) |
| ci-runner-02 (VM 304, .34) | **not deployed** (TASK-078 blocked: egress filter, node) | planned 4 vCPU, 5 GiB, 2 slots | — | — | — |
| deploy-runner-01 (VM 302) | pve-compute | 6 vCPU, 4 GiB; 1 slot, host mode | Host execution | Proxmox API | Deployment credentials (ADR-014): **excluded** |
| Workstation (today's gate) | mgmt-control-01 | 12 CPUs, 9 GB; the gate's drop-in caps it at 5 CPUs | systemd sandbox above | Internet; this host and the site denied | Nothing: `ProtectHome`, no token |

**Nodes.** pve-compute has 32 threads and 30 GiB, with 5 GiB free on 2026-12-04 (\[verify live\] today). pve-lab is
refused (ADR-025, standing rule).

**Queue.** All CI of every repository shares ci-runner-01's slots: every push to homelab-iac starts three workflows,
the organizations' and the private repositories' runs and any fork pull request come on top. Queue time per workflow is in the CI dashboard (TASK-112).

**Fit of one steps unit on a runner job:**

| Resource | The unit | A job (TASK-078's limits) |
|---|---|---|
| CPU | 5.07 cores on average | 2 CPUs |
| Memory | 1.80 GiB peak at 4 jobs (TASK-112, 5157a574) | 2 GiB |
| Time | 20 min on the workstation | 1 h limit |

At 2 CPUs a unit needs at least 46–51 min (5500–6100 CPU-seconds), inferred from the audit's CPU figures, plus queue
time. The whole of today's CI capacity is that one 4-vCPU VM, fewer CPUs than the unit's average use, and it serves
every repository. **No existing runner can run the gate without new capacity, and adding it is an approval in any
option.**

**Runtime image** (ci-base 1.0.0, pinned by digest `955bc9c5…` in configure-ci-runner.yml):

| Tool | In the image | Notes |
|---|---|---|
| bash 5.2.15, git, curl, jq, python3 3.11, venv, node 22.23.5 | yes | |
| gitleaks 8.30.1 | yes | sha-checked |
| docker-compose 2.39.4, terraform 1.16.1, tofu 1.13.9, kubectl 1.35.8, python 3.14.0 | no | Of the `--check-tools` set (`TOOLS`), only gitleaks is in the image. validate.yml downloads these per run with the **same sha256 pins** as `TOOLS` (tests/merge-gate.py compares them). |
| PyYAML | no | Main's parser needs it |

**Facts unknown from the repository (for the lead to read live):**

| Fact | How to read it |
|---|---|
| ci-runner-01's running configuration: slots, job limits, whether validation jobs may mount the socket | `/etc/forgejo-runner/config.yml` on the VM |
| pve-compute's free memory today | `make ci-runner-pool-preflight` |
| Current Validate duration and queue time on ci-runner-01 | CI dashboard, `make ci-collector-baseline` |
| Organization and Homelab secrets visible to ci-runner-01's jobs | Forgejo settings |
| Whether `main` is a protected branch, and who may push it | Forgejo settings |
| Whether `act-toolcache` or other shared volumes exist on ci-runner-01 | `sudo podman volume ls` |

### 3. Forgejo behaviour that decides the options

| # | Behaviour | Status |
|---|---|---|
| G1 | When an event fires, Forgejo reads workflows from that event's commit (`ListWorkflows(commit)`). For a tag push, the run's `commit_sha` is the tagged commit. | \[source\] [REF](/docs/reference/external/forgejo-17-0-1-which-workflow-files-actions-reads); tag push \[live-read\] in [ci-runners](/docs/guides/ci-runners); a branch push \[verify live\] |
| G2 | The `on.push.branches` filter is part of the workflow file. **A pushed candidate's own files decide what its push runs**, and an added `on: push` workflow runs on any branch. | \[docs\] reference, `on.push` |
| G3 | `workflow_dispatch` reads the workflow from the commit of the dispatch's `ref` (`GetWorkflowFromCommit`: `ExpandRef`, `GetCommit`, `ListWorkflows`). The run gets `CommitSHA` = that commit, `Event` = `workflow_dispatch` and `TriggerUser` = the caller. | \[source\] services/actions/workflows.go |
| G4 | `POST …/actions/workflows/{file}/dispatches` with `return_run_info` answers 201 with the run id, its number and its jobs. The permission it requires is not set in that handler. | \[source\] routers/api/v1/repo/action.go; permission \[verify live\] (inferred: write on Actions) |
| G5 | `run-name` is "evaluated once, server-side, when the run is created", and may use `inputs`. | \[docs\] reference. That `inputs` resolves for a dispatch: \[verify live\] (the source calls `EvaluateRunName()` without arguments) |
| G6 | A run carries `workflow_id`, `event`, `commit_sha`, `title`, `trigger_user`, `status`; its jobs carry `status` and `runs_on`. | \[live-read\] [REF](/docs/reference/external/forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric) |
| G7 | A task's token has **write** access to its own repository unless the run comes from a fork pull request. Other repositories see it as the Actions pseudo-user. Whether a workflow `permissions:` key narrows it is undocumented. | \[source\] models/perm/access/repo_permission.go; `permissions:` \[verify live\] |
| G8 | Every secret of the repository and its owner reaches every non-fork job, whatever its workflow. | \[docs\] + \[source\], in [ci-runners](/docs/guides/ci-runners) |
| G9 | `runs-on` may name any label the repository's runners serve; nothing binds a label to an event or a ref. | \[docs\] admin security |
| G10 | A push to a ref that is neither a branch nor a tag (`refs/gate/<sha>`): is it accepted, and does it start a run? The docs are silent. | \[verify live\] |
| G11 | A repository with the Actions unit disabled starts no run on push. | \[verify live\] (inferred) |
| G12 | Is the task token in every step's environment (e.g. `ACTIONS_RUNTIME_TOKEN`), or only where referenced? Does a push made with that token start new runs? | \[verify live\] (forgejo-runner source) |

Consequences for any Forgejo-based option:

1. A candidate is **never pushed to a branch of a repository whose Actions has runners** (G1, G2). That rules out
   `refs/heads/gate/*` in homelab-iac.
2. The trusted definition comes only from a **dispatch on the trusted repository's `main`** (G3). The run id the
   dispatch returns (G4) is the only run the lead accepts.
3. A candidate job inside homelab-iac receives `REGISTRY_PUBLISH_*` and a write token on the public repository
   (G7, G8). Either is a credential exposed to unmerged code, against the directive. So candidates run in homelab-iac
   only after ADR-028 removes those secrets, **and** only if G7 can be narrowed. Otherwise they run in a separate
   repository that holds no secret.

### 4. Options

The two-repository layout used by (a)–(c):

| Repository | Visibility | Actions | Contents | Who pushes |
|---|---|---|---|---|
| **gate** | private | on | Only the trusted dispatch workflow on its `main` | The lead |
| **candidates** | public, so the gate job can read it anonymously | off (G11) | Candidates | The lead pushes only after the local trusted checks pass. So the candidate is already secret-scanned when it becomes public. |

A candidate is public before its merge, and also if it is rejected.

| | (a) Whole steps unit on a Forgejo runner | (b) Split: checks, self-test, decision local; heavy plan remote | (c) Remote advisory only | (d) Dedicated validation guest, same unit model, no Forgejo |
|---|---|---|---|---|
| Candidate transport | The lead pushes `sha` to **candidates** as `refs/heads/c/<sha>` (Actions off, G11) or as `refs/gate/<sha>` in **gate** (G10). Only the lead pushes. | as (a) | as (a) | The lead runs `git push` over SSH into the guest's bare `candidates.git`, as today into `/srv/merge-gate/candidates.git`. No Forgejo involved. |
| Trigger and workflow revision | The lead dispatches `gate.yml` on **gate**'s `main` (G3), with inputs `sha`, `tree`, `base` and `run-name: gate ${{ inputs.sha }}` (G5). The workflow is the blob at `run.commit_sha`. | as (a), one run with N jobs (a matrix over plan slices) | as (a) | `sudo -n systemd-run` over SSH: the same argv as today |
| Gate code and plan that run | Before any candidate code, the job's first steps take main's `merge-gate.sh`, parser and harness at `base` (fetched anonymously from homelab-iac and checked against `base`'s tree). They install hash-pinned PyYAML, then derive the plan. | Same code, but the lead derives the plan and the slices locally and passes a plan digest | as (a) | The lead copies its own code into a read-only directory on the guest and checks its sha256 manifest there; the plan is derived locally, as today |
| Tool versions | Pinned sha256 downloads, as in validate.yml; the image by the label's digest | as (a) | as (a) | `--check-tools` against the guest's root-owned tools directory (agent_worker role), as today |
| What candidate steps can do to the evidence | Print any line, including fake `PASS` or skip lines; fail their own step; write artifacts. As root in the container they can rewrite later steps' files, which is equivalent to today, where steps share the account and the checkout. They cannot change the run's `commit_sha`, `workflow_id`, `event`, `trigger_user` or `title` (server-set, G3/G5). They can use the task token: write on **gate** only (G7), and Actions are off on **candidates**. A container escape on a VM shared with fork pull requests (ci-runner-01 today, the pool later) could let a third party report a false success. | as (a) per job | Nothing decides on it | Same as today: lines are forgeable and guarded; the exit status is the manager's. An escape needs local root on a guest that holds no credential. |
| End-to-end evidence chain | The lead keeps the run id from G4. Through the API with its own credential, it reads the run: `workflow_id` = `gate.yml`, `event` = `workflow_dispatch`, `commit_sha` = the gate `main` sha the lead pushed, `trigger_user` = the lead, `title` = `gate <sha>`, `status` success; then every job's `status`. It reads the log and applies `only_result` and `collect_skipped` to it, never as a decision. Locally it recomputes the code blob hashes at `base` and the gate workflow blob, and compares them with what it pushed to **gate**. | as (a), with every slice's job required | none | As today: the unit's exit status over SSH, the manager's summary, the code-copy manifest and the stray scans as root, all on the guest |
| Binding key (audit §6 terms) | base, source sha, tree; sha256 of the code copy (merge-gate.sh, parser, harness tree, ignore list); sha256 of the plan; **gate commit sha** and gate.yml blob; image digest (label configuration, \[verify live\] that the job log's set-up lines show it); tool pins (in main's parser); runner name from the job (G6) | as (a) plus the slice digest | — | As the audit's key, plus `host=` and the guest's SSH host key |
| A malicious candidate, compared with today | Today: it can make its own tests pass and lie in output lines, and nothing more. Here, additionally: (1) it is public before review; (2) a write token on **gate**: it can push a branch or edit **gate**'s `main` unless protected (\[verify live\]), and that would change the next run's definition; (3) LAN reach unless the egress filter is on; (4) it shares the VM with fork pull requests. It **cannot** authorize itself as long as the lead accepts only its own run id with gate `main` = what it pushed. | as (a) | The same exposure for no decision | Same as today, with a smaller payoff: the guest holds no credential, so an escape no longer reaches the lead's keys on the workstation |
| New things needing approval | Two repositories; a registration with a new label (e.g. `gate`) scoped to **gate**; a lead API token able to dispatch on **gate** (write); the egress filter on its runner; capacity (ci-runner-02 deployed with more than its planned 4 vCPU, or a runner of its own); `main` protected on **gate** | as (a) | as (a) | A guest (OpenTofu, through the pool root or its own); an SSH key held only by the lead, for a guest account with the gate's sudo rules; the guest's egress rule (internet yes, LAN no) |

**What stays local in every option:**

- the merge and its worktree;
- the trusted checks unit (secret scan, 14 s), which comes first and decides whether the candidate leaves the workstation;
- main's parser, the plan, and the accept flags;
- the maps patch: `MAPS-STALE` is accepted only from a lead-observed unit, so a remote stale result is a failure,
  and the lead regenerates the patch locally;
- the stamp, the fast-forward and the push to `main`;
- publication (`make sdk-release-upload`, ADR-028);
- every Phase, Forgejo or Proxmox credential.

**Remaining local cost per integration (audit §7):**

| | Wall time | CPU |
|---|---|---|
| Today, two steps units | 2700 s | about 3.2 h |
| Today, one steps unit | about 1300 s | about 1.6 h |
| (a), (d) | about 190 s (checks 14 s, lead overhead about 170 s, of which the stray scans are part; audit §10) | minutes |
| (b) | about 700–850 s (checks, controller environment 128–167 s, tests/merge-gate.py 470–535 s) | Keeps the largest inferred CPU sink, the self-test with its nested gates (audit §3), local |
| (c) | unchanged | unchanged |

### 5. Operations

| | (a)/(b) on a Forgejo runner | (d) guest |
|---|---|---|
| Runner or guest down, run interrupted | The lead cancels its run by id and falls back to the local unit under the budget, by its own choice, never the candidate's. The candidates ref is pruned like `gate/<sha>` (14 days). | The same fallback; leftovers on the guest are handled by `gate_idle`, as today (audit §10) |
| Queue against 20 min per unit | Behind ci-runner-01's slots, shared with every repository's CI (three workflows per homelab-iac push). Then 46–51 min or more at 2 CPUs per job. | None: a dedicated host behind the integration flock. About 20 min with 6 vCPU, inferred from the 5-core average. |
| Load per run | The whole of the only 4-vCPU runner for about an hour, starving every other repository's CI | 5 cores for 20 min on a node with 32 threads; memory 1.8 GiB peak, so a 6 GiB guest |
| Cache and image reuse | The image is reused (digest). No cache server for gate jobs: the runner's cache is writable by fork pull requests. The rebuild costs 128–167 s per job, and again per slice in (b). | The tools directory is root-owned and verified per run. A lead-owned read-only cache is possible later (audit A). |
| Gate report and collector (TASK-112) | `units.tsv` gains `host`, run id, queue seconds and runner. The **gate** repository is added to the collector's `repositories.yaml`. | `units.tsv` gains `host=`. The rest is unchanged, because the report is the lead's. |
| The lead's commands | `lead-integrate.sh <ref>` plus a remote mode chosen by the lead (a flag or a lead-owned configuration file, not an environment variable from the candidate's side). The dispatch credential comes from Phase. | `lead-integrate.sh <ref>` with `--gate-host <name>`, the default kept in a lead-owned file. `local` is always available. |

## Inferences

1. **No existing Forgejo runner can carry trusted gate evidence without the same approvals a dedicated guest needs,
   plus more.** The pool does not exist; ci-runner-01 is the only runner. To be usable, (a) and (b) need:
   - two repositories;
   - a registration and a dispatch token;
   - the egress decision;
   - new capacity, because the only runner is smaller than one unit and serves all CI;
   - six live verifications (G4, G5, G7, G10–G12).

   Even then, the evidence would rest on container isolation on a VM that also runs fork pull requests. The only
   parts of the runner infrastructure to reuse are the pool's OpenTofu root (written, never applied), the cloud image
   and the sizing preflight.
2. **(b) relieves the least** for its complexity. The self-test, the largest inferred CPU sink, stays local; every
   slice repeats the 175 s serial prefix; and slicing needs new plan logic in main's parser.
3. **(c) changes no decision and adds load and exposure.** Not worth building.
4. **(d) keeps today's evidence model unchanged** (lead-observed exit status, the same guards, the same stamp). It
   moves candidate code off the machine that holds the lead's credentials, and it adds no credential to any job.
5. **The correction does not change the recommendation; it strengthens it.** Nothing in (d) relied on a second
   runner. What changes is the comparison: (a) and (b) would not land on a separate pool but on the one VM that
   carries all CI, the private repositories and the publication process, unless ci-runner-02 or another runner is
   deployed first.

## Recommendation

**Option (d):** a dedicated validation guest with no credentials, driven by the lead with the same unit model.
Local execution under the budget stays the fallback.

**Smallest first increment, reversible, with no credential added to a job:**

1. Before any remote work, the audit's corrections B1 (candidate unit only when the executor changed) and B4 (reuse
   a passed unit by key). They halve local cost on gate changes and retries with no new trust surface.
2. Give `lead-integrate.sh` a host-agnostic unit runner: `--gate-host local` by default, with identical behaviour,
   and a `host=` field in the stamp and the report. Removing the flag reverts it.
3. One guest built from `terraform/stacks/ci-runner-pool`'s module and cloud image, configured by the
   `agent_worker` role's `merge_gate` tasks only (no Forgejo runner), with egress to the internet but not the LAN.
   Then one integration on it, compared with the local run of the same candidate.

**Operator approvals needed:**

- **Guest:** a new guest with its VMID and address in the CI block, or the next free one. Size 6 vCPU, 6 GiB and
  48 GiB of disk on the node the preflight accepts.
- **Firewall:** its egress rule (resolver and edge only on the LAN, internet allowed), which is a network change.
- **Identity:** a new SSH key held only by the lead, for a guest account whose sudo rules are those the gate's role
  grants the lead today. This is a new privileged identity on that guest.
- **None of these:** a Forgejo token, a registration, a label or a repository.

**What to measure before going further:**

- Wall time and CPU per unit, from systemd's "CPU time consumed", on the guest and locally for the same key.
- The workstation's load and pressure during an integration.
- The guest's peak memory and process count.
- SSH and copy overhead.
- Fallbacks taken.
- Go further (a second guest, or moving the checks unit) only if integrations still queue, or the workstation still
  saturates, beside four agents.

**What should not be built:**

- Candidates pushed to any branch of a repository with runners.
- Candidate jobs in homelab-iac while `REGISTRY_PUBLISH_*` exist and G7 is unnarrowed.
- Evidence taken from job logs or artifacts.
- The maps patch from a remote unit.
- A cache shared with Forgejo runner jobs.
- Step-level remote resume (audit §6).
- A queue or scheduler of our own.
- The remote advisory mode (c).

## Open questions

- **Forgejo, for the lead to read live:** G1 (branch push), G4 (dispatch permission), G5 (`inputs` in `run-name`),
  G7 (`permissions:`), G10–G12. They matter only if option (a) is reconsidered.
- **Live facts listed in §2:** ci-runner-01's running configuration, pve-compute's free memory, Validate's current
  duration and queue time, organization secrets, whether `main` is protected, shared volumes.
- **Is the systemd 259 output parseable?** Whether systemd-run prints "CPU time consumed" and IP and IO accounting
  in a form to parse (audit C).
- **CI after the merge:** CI on main keeps running on ci-runner-01 (the pool once deployed) with the merged commit's
  workflows. Whether it may
  reuse the gate's evidence is TASK-080's question, not this one's.
