---
id: ARCH-dokulab-program
title: "DokuLab engineering program: roadmap, repositories and package registry"
summary: "Roadmap, repositories, package contracts, milestones, acceptance scenarios and the registry of actual repositories, packages, versions and consumers of the DokuLab program."
type: architecture
status: current
importance: 5
created: 2026-12-04
updated: 2026-12-04
tags: [architecture, program, sdk, packages, forgejo, renovate, plane]
component: program
related: [ADR-021, GUIDE-engineering-orchestration, ARCH-platform, M016, M017, M018, M019, M020, M021, M022]
related_decisions: [ADR-021, ADR-004, ADR-005, ADR-011, ADR-016, ADR-017, ADR-020]
related_implementations: []
---

# DokuLab engineering program

The program turns homelab-iac's working automation into independently versioned SDKs, published through
Forgejo, updated by Renovate, tracked in Plane, and consumed by homelab-iac (the authoritative infrastructure
consumer) and by an independent sandbox repository. Rules of operation: [ADR-021](../decisions/ADR-021-autonomous-engineering-program-standing-authorization-approv.md)
and the [orchestration guide](../guides/engineering-orchestration.md). This page states verified facts; intended
work is marked as planned and lives in the tasks.

## Overview

See the operating model and the architecture below; the registry is the current state.

## Operating model

DokuLab is an independent personal program; it is derived only from this repository, its infrastructure and
the operator's instructions (2026-12-04).

- One lead orchestrator session coordinates the whole program; up to four delegated agents execute at once
  across independent repositories, depth one; finished or blocked agents are reassigned to the next ready task.
- The lead commits, pushes, opens, reviews, merges, releases and publishes within ADR-021; it verifies every
  claimed result before recording it.
- Architecture, contracts, roadmap, milestones and the backlog live in this repository (`tasks/` until Plane
  takes over operational task management under an explicit ownership decision).
- Forgejo is the source of truth for code, pull requests, CI and published artifacts; Renovate maintains
  dependencies centrally; Plane gives API-driven project management and visibility.
- Value is shown by complete operational workflows that use the SDKs (M019 first), not by repository count.
- Recovery after compaction, usage limits or restarts follows the orchestration guide.

## Architecture

```mermaid
flowchart LR
  subgraph auto[doku-automation]
    SEC[doku-secrets-sdk]
    NB[doku-netbox-sdk]
    TOFU[doku-tofu-modules]
    ANS[doku-ansible-collection]
    PLN[doku-plane-sdk]
  end
  subgraph plat[doku-platform]
    REN[renovate-config]
    SBX[dokulab-sandbox]
  end
  REG[(Forgejo package registries)]
  SEC & NB & ANS & PLN -->|release CI| REG
  TOFU -->|Git tags| HL
  REG --> HL[Homelab/homelab-iac]
  REG --> SBX
  REN -.presets.-> RENJOB[Renovate CronJob in k3s]
  RENJOB -.pull requests.-> HL & auto & plat
  HL -->|Argo CD| K3S[(k3s: Renovate, Plane)]
```

- **SDK** (`doku-automation`): a capability with a public interface (Python API and CLI, OpenTofu module
  variables/outputs, Ansible role arguments), no DokuLab value in code or defaults, offline tests, its own
  version. Environment data stays in the consumer.
- **Consumer**: homelab-iac pins exact versions and owns all environment data, state and deployments. The
  sandbox repository proves the SDKs need nothing from homelab-iac.
- **Platform** (`doku-platform`): what the engineering process itself needs (Renovate presets, sandbox).
  Services (Renovate, Plane) are deployed from homelab-iac like every other service (ADR-011).

## Structure

Two organizations and one consumer, described under Architecture; conventions follow.

## Repository conventions

Every program repository has, before its first release: a README (purpose, install from the registry, usage,
configuration, examples), `AGENTS.md` (scope, commands, rules; a harness integration only where the operator
adds it), `CHANGELOG.md`, native packaging (Python: `pyproject.toml`), offline tests, `.forgejo/workflows/`
with pull-request validation and a `v*` tag release, a protected `main` (pull request and required checks), a
Renovate configuration extending `local>doku-platform/renovate-config`, and a security note (what it touches,
which credentials it expects from its caller, never stores). Versions follow SemVer; `0.x` until a consumer has
adopted the interface. A release is complete when the lead has installed the published artifact and a consumer
uses it.

## Registry

Actual state; update with each release and adoption. Forgejo host: the project's Forgejo (`origin`).

| Repository | Purpose | Package / artifact | Version | Consumers | Status | Task |
|---|---|---|---|---|---|---|
| `Homelab/homelab-iac` | authoritative infrastructure consumer | none | n/a | operator | live | |
| `doku-automation/doku-secrets-sdk` | secret-store client (Phase, recovery bundle) | PyPI `doku-secrets` | none yet | homelab-iac (planned) | repository created 2026-12-04 | TASK-050, TASK-051 |
| `doku-automation/doku-netbox-sdk` | inventory, IPAM, reconciliation | PyPI `doku-netbox` | none yet | homelab-iac (planned) | repository created 2026-12-04 | TASK-052, TASK-053 |
| `doku-platform/renovate-config` | shared Renovate presets, onboarded repositories | presets | none yet | Renovate | repository created 2026-12-04 | TASK-054 |
| `doku-automation/doku-tofu-modules` | OpenTofu modules (headless-vm first) | Git tags | planned | homelab-iac | not created | TASK-057 |
| `doku-automation/doku-ansible-collection` | `doku.infra` collection | collection archive | planned | homelab-iac | not created | TASK-060 |
| `doku-automation/doku-plane-sdk` | Plane API client and backlog sync | PyPI `doku-plane` | planned | lead session | not created | TASK-056 |
| `doku-platform/dokulab-sandbox` | independent consumer | none | planned | | not created | TASK-059 |

Organizations `doku-automation` and `doku-platform` exist (private, created 2026-12-04).

## Package dependencies

`doku-netbox` and `doku-plane` take tokens from their caller; neither depends on `doku-secrets`. Consumers wire
them: `doku-secrets run /netbox -- doku-netbox plan`. The first operational workflow (M019) depends on
`doku-secrets`, `doku-netbox` and the headless-vm module.

## Milestones and waves

| Program | Milestone | Outcome | Wave |
|---|---|---|---|
| M01 | [M016](../../milestones/M016-engineering-orchestration-and-the-modular-platform-program.md) | orchestration, worker isolation, durable assignments | 0 |
| M02 | [M017](../../milestones/M017-engineering-infrastructure-forgejo-organizations-package-pub.md) | organizations, CI and publication, Renovate, Plane | 1 |
| M03 | [M018](../../milestones/M018-automation-sdk-foundation.md) | secrets and NetBox SDKs, modules, collection, runtime, engine | 1–2 |
| M04 | [M019](../../milestones/M019-first-operational-workflow-a-disposable-linux-vm-end-to-end.md) | disposable VM end to end | 2 |
| M05 | [M020](../../milestones/M020-independent-sandbox-consumer.md) | sandbox consumer | 2–3 |
| M06 | [M021](../../milestones/M021-incremental-homelab-adoption-of-the-sdks.md) | homelab adoption without replacement | 2–3 |
| M07 | [M022](../../milestones/M022-advanced-infrastructure-engineering.md) | catalog, promotion, topology, recovery exercises | 3+ |

Wave 1 (now): conventions and credentials (TASK-049), doku-secrets (TASK-050), doku-netbox (TASK-052),
Renovate (TASK-054), Plane (TASK-055). Wave 2: adoption (TASK-051, TASK-053), modules (TASK-057), first
workflow (TASK-058), Plane as backlog (TASK-056). Wave 3: sandbox (TASK-059), collection (TASK-060). Vertical
delivery (M019) starts as soon as its three inputs are published; it does not wait for the rest of M018.

## Key flows

Release: tag, CI publishes, lead installs, consumer pins. Update: Renovate pull request, CI, review, merge.

## Acceptance scenarios

1. A clean virtualenv installs `doku-secrets==X` from the registry and `doku-secrets run /path -- env` exposes
   only that path's keys to the child.
2. homelab-iac CI and the operator's Make targets run unchanged after adoption.
3. Renovate opens a pull request for an outdated pin in an onboarded repository and never merges it.
4. A work item created through the Plane API appears on the program board with its dependency.
5. One command produces a monitored disposable VM and removes it again (M019).
6. The sandbox repository runs scenario 5 with published artifacts only (M020).

## Infrastructure dependencies

Forgejo 17.0.1 (TrueNAS app; its migration is a separate, later plan), ci-runner-01 (Podman jobs, capacity 2),
k3s (3 servers, about 9 GiB memory headroom on 2026-12-04), shared PostgreSQL, Garage S3, Phase, Traefik,
Authentik. Measured placement and capacity: [handoff](../handoff.md).

## Constraints

ADR-021 boundaries, ADR-020 placement, ADR-017 sign-on, no environment data in SDKs.

## Security and recovery

- Workers have no credential (TASK-048); the lead injects secrets only through the secret-store client.
- Bot accounts have the smallest scopes; their tokens live in Phase; package publication uses an
  organization secret that only tag-triggered jobs read.
- SDK repositories are recoverable from any clone; packages are rebuilt from tags. Plane's database and object
  storage are backed up like other application data (TASK-055).

## Adoption procedure

Pin the exact version; run the consumer's offline tests; for infrastructure code, plan before and after and
require an identical plan; adopt one consumer path at a time; keep the previous version installable for
rollback.

## Blockers

- Bot accounts need an admin-scoped Forgejo token (TASK-049): operator.
- Worker sessions need the worker account's Claude Code login (TASK-048): operator.
