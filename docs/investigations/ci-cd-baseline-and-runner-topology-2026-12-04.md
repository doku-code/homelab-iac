---
title: CI/CD baseline and runner topology (2026-12-04)
description: Measured runner topology, run durations and where a Validate run spends its time, before the M024 optimisations; the numbers TASK-082 compares against.
published: true
tags:
- investigation
- current
- ci
- runners
- performance
editor: markdown
date: '2026-12-05T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# CI/CD baseline and runner topology (2026-12-04)

> **ID:** INV-ci-cd-baseline-and-runner-topology-2026-12-04 · **Type:** investigation · **Status:** current · **Updated:** 2026-12-05 · **Source:** Homelab/homelab-iac · commit [05d693aa7cf0](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/05d693aa7cf01b9be76be40c45a035ea762a202b/docs/investigations/ci-cd-baseline-and-runner-topology-2026-12-04.md) · `docs/investigations/ci-cd-baseline-and-runner-topology-2026-12-04.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/ci-cd-baseline-and-runner-topology-2026-12-04.md)
>
> **Related:** [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [TASK-077 — CI baseline and execution architecture: runner topology, measured bottlenecks, pool and trust-boundary decision](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-077-ci-baseline-and-execution-architecture-runner-topology-measu.md) · [TASK-078 — General-purpose runner pool: ci-runner-02 on pve-lab through IaC, shared label, tuned capacity on ci-runner-01](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-078-general-purpose-runner-pool-ci-runner-02-on-pve-lab-through.md) · [TASK-079 — CI runtime images and caching: prebuilt, digest-pinned tools instead of per-run installation](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-079-ci-runtime-images-and-caching-prebuilt-digest-pinned-tools-i.md) · [TASK-080 — Workflow architecture: parallel jobs, superseded runs, merge-gate evidence reuse, reusable conventions for repositories](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-080-workflow-architecture-parallel-jobs-superseded-runs-merge-ga.md) · [TASK-081 — Runner observability: host metrics, Forgejo Actions queue and duration metrics, dashboard and alerts](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-081-runner-observability-host-metrics-forgejo-actions-queue-and.md) · [TASK-082 — CI throughput verification: representative concurrent workloads against the baseline](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-082-ci-throughput-verification-representative-concurrent-workloa.md)

## Question

Where does CI time go today, on which runners, and what limits throughput, before any M024 change? These are the
numbers [TASK-082](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-082-ci-throughput-verification-representative-concurrent-workloa.md) compares
against.

## Method

Read-only, on 2026-12-04: the Forgejo API (last 50 runs per repository and the runs of the last 7 days), the job
logs of one green Validate run, `podman` and `systemd` on the runner VM over SSH, the Proxmox API for guests and
node load. Forgejo's API reports no queue time (a run's created and started times are equal), so every duration
below **includes waiting for a slot**.

## Findings

### Runners (Forgejo 17.0.1, forgejo-runner 13.0.0, podman with the rootful socket)

| Runner | Guest | Resources | Slots | Serves |
|---|---|---|---|---|
| `ci-runner-01` | VM 303 on `pve-compute`, 192.168.0.33 | 4 vCPU, 6 GiB, 48 GiB on NVMe (26 GiB used) | 2, shared by six registrations | repositories homelab-iac (`homelab-iac`), cem (`cem`), forgejo-custom-theme (`forgejo-theme`), oss-archive; organizations doku-automation (`doku-ci`) and doku-platform (`doku-platform-ci`) |
| `deploy-runner-01` | VM 302 on `pve-compute` | 6 vCPU, 4 GiB | 1, host execution | `homelab-deploy`: gated deployments only (ADR-008) |

- Every label on `ci-runner-01` but cem's runs the image `git.doku-lab.net/doku-code/ci-base:1.0.0` (1.37 GB).
- One runner process serves validation and publication: its `valid_volumes` admit the podman socket (publication
  workflows) and the `oss-archive-cache` volume, so a validation job on the same labels could mount the socket.
- podman holds 7 local volumes, 21 GB, 20 GB of it reclaimable; nothing prunes them.
- `ci-runner-01` is not monitored (no Alloy, no node metrics). Organization Homelab has no organization runner.
- homelab-iac's workflows: `validate.yml`, `harness-docs-validate.yml`, `harness-wiki-publish.yml`,
  `publish-ci-base.yml` on `homelab-iac`; `deploy.yml` on `homelab-deploy`.

### Durations (seconds, waiting included)

| Repository, workflow | p50 | p90 | max |
|---|---|---|---|
| homelab-iac, Validate | 168 | 191 | 297 |
| homelab-iac, docs check | 16 | | |
| homelab-iac, wiki publish | 19 | | |
| doku-ansible-collection, check | 75 | 94 | |
| doku-netbox-sdk, test | 65 | | |
| doku-secrets-sdk, test | 28 | 67 | |
| doku-plane-sdk, test | 28 | 46 | |
| doku-tofu-modules | 11 | | |

- 183 runs in 7 days (26 a day); **148 of them were created while two others were in flight**, that is, with both
  slots taken. Every push to homelab-iac starts three workflows at once on those two slots.
- Inside one green Validate run of 177 s: about 39 s of setup (apt, Terraform download, standalone Python download,
  virtual environment rebuilt with pip, Ansible collections), then about 130 s of tests, one after another in a single
  job; the Plane contract test takes 8 s.
- A newer push already cancels a superseded Validate run.

### Hosts

| Node | Threads | Memory | 7-day CPU average | Notes |
|---|---|---|---|---|
| `pve-compute` | 32 | 30 GiB, 5 GiB free | 1.6 % | both runner VMs |
| `pve-lab` | 16 | 28 GiB, 10.7 GiB free | 3.6 % | 366 GiB free on NVMe thin; k3s-server-03, infra-identity-01, pg-02, dns-02; holding node for maintenance, disposable slots |

## Inferences

- Throughput is limited by the two slots, not by the hosts: both nodes are almost idle on CPU. Memory is the scarce
  resource on both.
- About a fifth of a Validate run is setup that a prepared image or a cache would remove; the rest is sequential
  tests that could run as parallel groups.
- Publication and validation sharing one runner process is a trust-boundary defect, independent of performance.

## Open questions

- Real queue time per run: not available from the API; TASK-081 has to measure it (runner logs or the database's
  task table through a read-only exporter).
- How much memory a validation job needs at peak (decides slots per runner): to measure on the runner before
  TASK-078 fixes the numbers.
