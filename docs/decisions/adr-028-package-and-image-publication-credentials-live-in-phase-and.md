---
title: ADR-028 — Package and image publication credentials live in Phase and are used from the workstation
description: 'No runner configuration and no Forgejo secret holds a package or image publication credential: CI builds and checks, the workstation uploads through a gated Make target (TASK-113).'
published: true
tags:
- decision
- proposed
- ci
- security
- packages
- supply-chain
editor: markdown
date: '2026-12-22T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# ADR-028 — Package and image publication credentials live in Phase and are used from the workstation

> **ID:** ADR-028 · **Type:** decision · **Status:** proposed · **Updated:** 2026-12-22 · **Source:** Homelab/homelab-iac · commit [f71dc71a3c8b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f71dc71a3c8b0ed1fe410ba5a76eb4443e97bf38/docs/decisions/ADR-028-package-and-image-publication-credentials-live-in-phase-and.md) · `docs/decisions/ADR-028-package-and-image-publication-credentials-live-in-phase-and.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-028-package-and-image-publication-credentials-live-in-phase-and.md)
>
> **Related:** [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-025: CI execution architecture](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general) · [CI runners: the pool, the publication process, rebuild and capacity expansion](/docs/guides/ci-runners) · [TASK-113 — Publication trust and supply chain: SDK releases on a trusted runner, CI image rebuilt and pinned by digest, safe install instructions, wiki readers not administrators](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-113-publication-trust-and-supply-chain-sdk-releases-on-a-trusted.md)

> Note of 2026-12-22 (#781): applied in part, as the [CI runner guide](/docs/guides/ci-runners) stands (2026-12-10): SDK packages are uploaded from the workstation and no runner configuration holds a publication credential; `publish-ci-base.yml` still pushes the CI image with `REGISTRY_PUBLISH_*` (the image path is a design only). Formal acceptance by the operator not recorded.

The number is the harness's next free one; the lead renumbers it if needed.

## Context

The SDK release workflows uploaded with `PACKAGE_PUBLISH_*`, Forgejo secrets. Forgejo 17 hands every secret of a
repository and its owner to every non-fork job of that repository, on whichever runner serves it, whatever the
workflow names; secrets cannot be limited to a branch, an event or an environment. So the upload token reached the
shared validation pool with every CI job of the SDKs (audit A2-01), and homelab-iac's `REGISTRY_PUBLISH_*` reach every
non-fork job of homelab-iac. A runner label cannot be bound to an event or a ref either: any writer's branch, or an
approved fork pull request, can ask for any label. [ADR-008](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only)
already keeps credentialed infrastructure operations on the workstation behind gated Make targets.

## Decision

Package and image publication credentials live in Phase and are used only on the workstation, by gated Make targets
that the lead runs under `scripts/secrets.py run`. No runner configuration and no Forgejo secret holds one. CI builds,
tests and checks the artifact without any credential; the workstation fetches the artifact anonymously, checks it again
against `git archive` of the tag with homelab-iac's own reviewed check, uploads with hash-locked tools, and reads the
registry back. For the SDKs: `make sdk-release-upload` (store path `/forgejo-packages`). For the CI images: the same
pattern in a later task (the guide's proposal); until then `REGISTRY_PUBLISH_*` remain and the digest pinning of every
runner label is the guard.

## Alternatives considered

- **A release runner process holding the credential in its own configuration** (round 0 of TASK-113) — the runner
  injects it into every job it takes while it is on, whichever workflow asked for the label (an approved fork pull
  request included); the value is not masked in public job logs; cancelling the waiting jobs before turning it on is
  a race; and it shares a host with the process that mounts the Podman socket.
- **Forgejo secrets with tag protection** — tag protection limits who starts a release run, not who receives the
  secret: every other non-fork job of the repository (any writer's branch, Renovate's) receives it too, on the pool.
- **Repository instead of organization secrets** — narrows the set of repositories, not the set of jobs; same as above.

## Consequences

- A release needs the lead at the workstation (a plan, then an approved upload) within the artifact's one-day
  retention; the upload cannot happen unattended.
- The credential-holding host now parses untrusted input: a run artifact's zip, the wheel's zip and the sdist's tar,
  `pyproject.toml` (TOML) and METADATA from the tag, all with the standard library, in memory, size-bounded and never
  extracted; and it clones an untrusted repository (bare, anonymous, no git configuration, nothing checked out or
  run). A parser flaw in those would run on the machine that holds Phase; the bounds and the plan mode (no
  credential in the environment) limit it, they do not remove it.
- The check proves the uploaded files are the tagged source; it does not judge the source: the lead reads the tag's
  diff, and only the operator's account may push `v*` tags (tag protection).
- Follow-up: the CI image publication moves to the workstation as well (then `REGISTRY_PUBLISH_*`, `publish-ci-base.yml`
  and the `publish` runner process go); doku-ansible-collection's release job, which writes releases with a job token
  on the pool, may follow the same path. Unverified on 2026-12-07: that Forgejo 17.0.1 serves an unexpired run artifact
  to an anonymous client; if not, the workstation builds from `git archive` of the tag with hash-locked tools instead.
