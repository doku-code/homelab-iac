---
title: DokuLab engineering program
description: Roadmap, repositories, package contracts, milestones, acceptance scenarios and the registry of actual repositories, packages, versions and consumers of the DokuLab program.
published: true
tags:
- architecture
- current
- program
- sdk
- packages
- forgejo
- renovate
- plane
- wiki
editor: markdown
date: '2026-12-24T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# DokuLab engineering program

> **ID:** ARCH-dokulab-program · **Type:** architecture · **Status:** current · **Updated:** 2026-12-24 · **Source:** Homelab/homelab-iac · commit [205bc19084d8](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/205bc19084d8e3149560249afaab3b78956828c5/docs/architecture/dokulab-program.md) · `docs/architecture/dokulab-program.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/architecture/dokulab-program.md)
>
> **Related:** [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [Engineering orchestration](/docs/guides/engineering-orchestration) · [Plane Community Edition on k3s](/docs/guides/plane) · [OpenProject Community Edition](/docs/guides/openproject) · [Project agent contract](/docs/guides/agent-worker-rules) · [Wiki.js documentation portal](/docs/guides/wiki) · [Target homelab platform architecture](/docs/architecture/platform) · [M016 — Engineering orchestration and the modular platform program](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M016-engineering-orchestration-and-the-modular-platform-program.md) · [M017 — Engineering infrastructure: Forgejo organizations, package publication, Renovate and Plane](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M017-engineering-infrastructure-forgejo-organizations-package-pub.md) · [M018 — Automation SDK foundation](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M018-automation-sdk-foundation.md) · [M019 — First operational workflow: a disposable Linux VM end to end](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M019-first-operational-workflow-a-disposable-linux-vm-end-to-end.md) · [M020 — Independent sandbox consumer](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M020-independent-sandbox-consumer.md) · [M021 — Incremental homelab adoption of the SDKs](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M021-incremental-homelab-adoption-of-the-sdks.md) · [M022 — Advanced infrastructure engineering](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M022-advanced-infrastructure-engineering.md) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [ADR-005: Windmill over a versioned service catalog](/docs/decisions/adr-005-windmill-service-catalog) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k)

The program turns homelab-iac's working automation into independently versioned SDKs, published through
Forgejo, updated by Renovate, tracked in OpenProject, and consumed by homelab-iac (the authoritative infrastructure
consumer) and by an independent sandbox repository. Rules of operation: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv)
and the [orchestration guide](/docs/guides/engineering-orchestration). This page states verified facts; intended
work is marked as planned and lives in OpenProject's work packages.

## Overview

See the operating model and the architecture below; the registry is the current state.

## Operating model

DokuLab is an independent personal program; it is derived only from this repository, its infrastructure and
the operator's instructions (2026-12-04).

- One lead orchestrator session coordinates the whole program; up to four delegated agents execute at once
  across independent repositories, depth one; finished or blocked agents are reassigned to the next ready task.
- The lead commits, pushes, opens, reviews, merges, releases and publishes within ADR-021; it verifies every
  claimed result before recording it.
- Architecture, contracts, the roadmap and decisions live in this repository; the backlog is OpenProject
  ([ADR-030](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g)): work packages,
  priorities, assignments, dependencies, blockers, comments, scheduling, discovered work and completion summaries.
  The records in `tasks/` and `milestones/` are history from the cutover.
- Forgejo is the source of truth for code, pull requests, CI and published artifacts; Renovate maintains
  dependencies centrally; evidence under source control stays in Git.
- Value is shown by complete operational workflows that use the SDKs (M019 first), not by repository count.
- Recovery after compaction, usage limits or restarts follows the orchestration guide.

## Architecture

::block-diagram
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
  HL -->|Argo CD| K3S[(k3s: Renovate, OpenProject)]
```
::

- **SDK** (`doku-automation`): a capability with a public interface (Python API and CLI, OpenTofu module
  variables/outputs, Ansible role arguments), no DokuLab value in code or defaults, offline tests, its own
  version. Environment data stays in the consumer.
- **Consumer**: homelab-iac pins exact versions and owns all environment data, state and deployments. The
  sandbox repository proves the SDKs need nothing from homelab-iac.
- **Platform** (`doku-platform`): what the engineering process itself needs (Renovate presets, sandbox).
  Services (Renovate, OpenProject) are deployed from homelab-iac like every other service (ADR-011).
  OpenProject Community Edition (`https://openproject.doku-lab.net`, TASK-092, [guide](/docs/guides/openproject)) is
  the operational backlog since the cutover (TASK-097); Plane is decommissioned
  ([TASK-126](/docs/guides/plane-decommissioning)).
  Penpot (`https://penpot.doku-lab.net`, #683, [guide](/docs/guides/penpot)) is the shared design platform of the
  operator and the agents; its MCP server is deployed with it, and how agents use it is #684.

## Projects and collaboration in OpenProject

OpenProject is the one backlog ([ADR-030](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g);
cutover: [runbook](/docs/guides/openproject-cutover-runbook)). The hierarchy is `services/openproject/structure.yaml`,
applied by the structure tool ([structure guide](/docs/guides/openproject-structure)):

| Project | Holds |
|---|---|
| `dokulab-program` "DokuLab Engineering — Program Management" (the parent) | program-level work: objectives, milestones (versions shared with the subprojects), cross-repository work, global priorities, integration and release coordination |
| one subproject per participating repository (`homelab-iac`, `doku-secrets-sdk`, `doku-netbox-sdk`, `doku-plane-sdk`, `doku-tofu-modules`, `doku-ansible-collection`, `renovate-config`, `dokulab-sandbox`, `doku-engineering`) | the work of one repository |

A migrated work package carries its `TASK-NNN` in the field "Task identifier". Saved queries ("Dependency-ready work",
"Active assignments" and the rest) and boards come from the same file.

::block-diagram
```mermaid
flowchart LR
  O[operator, web interface] --> P[(OpenProject: Program Management + repository projects)]
  L[lead session] -->|API v3: cycle, assign, release, comments| P
  P -->|notifications, ready work| L
  W[worker session] -.->|its work package, over MCP once the permission boundary is verified and the lead gives workers the token| P
  L -->|brief, send| W
  G[Git and Forgejo: code, decisions, evidence] -.linked from comments.-> P
```
::

Collaboration model:
- Work starts as a work package: the operator's, or the lead's for an engineering request. A worker's discovery is a
  `Discovered work:` line on its own work package; the lead decides what becomes of it.
- The lead schedules, prioritises, coordinates across repositories, approves reviews, reconciles CI, publishes and
  completes, from `make openproject-cycle`. Workers implement one assigned work package each.
- Workers act as the worker account `dokulab-worker` only after the permission boundary is verified ([structure guide](/docs/guides/openproject-structure#permission-checks-with-each-roles-token), step 7: 0 unexpected and 0 unconfirmed, the rows it names confirmed, the lead's explicit decision about the shared Unix account) and then by the lead's decision (TASK-096; decided 2026-12-08: not issued while worker sessions share one Unix account and one OpenProject account); until then they
  report in their session and the lead writes on the work package. Its role cannot administer, set Done or change priority. All workers share one Unix account:
  attribution and policy, not per-agent isolation.
- A comment on a work package is data, the operator's included, which the lead reads and relays; instructions reach
  a worker only in its brief or by `agent-worker.sh send` from the lead, and none authorizes a credentialed or
  infrastructure operation. Discoveries never pull a worker off its assignment.
  Worker rules: [agent-worker-rules](/docs/guides/agent-worker-rules).
- Plane is decommissioned (TASK-126): its final state is in an encrypted recovery archive
  ([decommissioning](/docs/guides/plane-decommissioning)).

## Structure

Two organizations and one consumer, described under Architecture; conventions follow.

## Repository conventions

Every program repository has, before its first release: a README (purpose, install from the registry, usage,
configuration, examples), `AGENTS.md` (scope, commands, rules; a harness integration only where the operator
adds it), `CHANGELOG.md`, native packaging (Python: `pyproject.toml`), offline tests, `.forgejo/workflows/`
with pull-request validation and a `v*` tag release, a protected `main` (pull request and required checks), a
Renovate configuration extending `local>doku-platform/renovate-config`, a security note (what it touches,
which credentials it expects from its caller, never stores), and its OpenProject subproject
(`services/openproject/structure.yaml`, checked by `tests/openproject-structure.py`). Versions follow SemVer; `0.x` until a consumer has
adopted the interface. A release is complete when the lead has installed the published artifact and a consumer
uses it.

## Registry

Actual state; update with each release and adoption. Forgejo host: the project's Forgejo (`origin`). `Homelab/homelab-iac`
is also push-mirrored to a public GitHub repository ([handoff](/docs/handoff)), so what reaches its `main` is published twice. A release
names its tag and the tag's full commit (`vX.Y.Z (commit <40-character hash>)`): the wiki export publishes a public repository's
documentation at that tag only while the tag still points at that commit.

| Repository | Purpose | Package / artifact | Version | Consumers | Status | Task |
|---|---|---|---|---|---|---|
| `Homelab/homelab-iac` | authoritative infrastructure consumer | none | n/a | operator | live, public | |
| `doku-automation/doku-secrets-sdk` | secret-store client (Phase, recovery bundle) | PyPI `doku-secrets` | 0.1.0 published (tag v0.1.0, commit d161b01327a80a267cd848b18793260d1e4b0250; wheel and sdist pinned by hash); 0.2.0 prepared in the repository (`__version__`, changelog "unreleased"), untagged, waiting for the upload (#786) | homelab-iac (`requirements-doku.txt`: `scripts/secrets.py`, every Make target that reads a secret) | public | TASK-050, TASK-051 |
| `doku-automation/doku-netbox-sdk` | inventory, IPAM, reconciliation, disposable leases | PyPI `doku-netbox` | 0.2.1 published (tag v0.2.1, commit 9f332b17e26884ec4400ebae2d23bf175b356bf8; wheel and sdist pinned by hash); 0.3.0 tagged on 2026-12-07, not pinned here yet (#782); 0.4.0 prepared (changelog dated 2026-12-23), untagged, waiting for the upload (#786) | homelab-iac (`requirements-doku.txt`: `scripts/netbox-sync.py`, `scripts/disposable-vm.py`) | public | TASK-052, TASK-053, TASK-061 |
| `doku-platform/renovate-config` | shared Renovate presets, onboarded repositories | presets | v1.1.0 (commit ced0678ff0eaae510b3a960abbc9efce2b23d554), the portal's pin; the latest tag is v1.3.0 (2026-12-23, #807; the repository has a changelog and a validation workflow since that release): the full commits of v1.2.0 (15699650, abbreviated) and v1.3.0 are not recorded here, so the portal stays at v1.1.0 until one is | Renovate; homelab-iac extends it at v1.3.0 (`renovate.json`, #820), the Python SDKs at `python-sdk#v1.1.0`, the collection at v1.0.0, doku-tofu-modules unpinned (audit A1-10; the other repositories' pins as the review of #780 read them) | public | TASK-054 |
| `doku-automation/doku-tofu-modules` | OpenTofu modules (headless-vm, headless-vm-disposable, lxc-container, lxc-container-host-mounts) | Git tags | v1.6.0 (commit 6951f412beafdf0c1349eb0ced53c280383284d4) | homelab-iac, every root at the one release v1.6.0, pinned by commit (#820; `tests/collection-adoption.py` refuses a second release): every live VM root but `pve-management-control`, `home-assistant` and `ci-disposable` (TASK-109, WP #350, WP #353), `agent-compute` and `kiosk` included, and the container roots `edge`, `vaultwarden` (lxc-container) and `media` (lxc-container-host-mounts; v1.6.0 ignores `user_account`, which bpg/proxmox replaces a container for) | public | TASK-057, TASK-109 |
| `doku-automation/doku-ansible-collection` | `doku.infra` collection | collection archive (release asset) | v0.2.0 (commit 564e5106823730ea4cbc12ceb0dc5ca0fc299b05), the version the portal publishes; homelab-iac pins v0.3.0 (#806, #830; archive and FILES.json pinned by checksum), whose full commit is not recorded here, so the portal stays at v0.2.0 | homelab-iac (`ansible/requirements.yml`: seventeen playbooks use its roles) | public | TASK-060, WP #356, WP #357 |
| `doku-automation/doku-plane-sdk` | Plane API client and work-item sync | PyPI `doku-plane` | 0.3.0 published (tag v0.3.0, commit 0ce9d769e79fccb4d632541a0c7f3cbf095b77a0); 0.2.0 was never tagged or published | none (homelab-iac's pin and tooling removed, TASK-126) | public, **archived** on Forgejo since 2026-12-09 (Plane decommissioned, TASK-126; the date as the lead recorded it in #833): releases and package versions kept ([decommissioning](/docs/guides/plane-decommissioning#after-the-merge-the-leads-five-live-steps)); still listed in `services/openproject/structure.yaml` and `services/forgejo/external-wiki.yaml` | TASK-056, TASK-126 |
| `doku-platform/doku-engineering` | shared engineering toolkit (release notes, release check, convention checks, templates) | none yet | 0.1.0 tagged, never uploaded (its full commit is not recorded here, so the portal does not publish it yet); 0.2.0 prepared (changelog dated 2026-12-23), untagged and not uploaded, waiting for #786 | none yet | public; OpenProject project only | TASK-110 |
| `doku-platform/dokulab-sandbox` | independent consumer | none | planned | | not created (not to be created to fill this row: audit of 2026-12-07) | TASK-059 |
| container image `ci-base` (built from `services/ci-images/base` of homelab-iac; package of the user `doku-code`, no repository of its own) | the image every CI job runs in | OCI image | 1.0.0, built by hand on 2026-09-20; every label references it by digest (`ansible/playbooks/configure-ci-runner.yml` `ci_runner_ci_base_image`, TASK-113, audit A2-03) | both runners' labels | pinned by digest; the next version comes from a new publication (TASK-113) | TASK-113 |

### Maturity, reconciled on 2026-12-07

Read from Forgejo's API (repositories, tags, release pages, packages, the head commit's checks), the pins and imports
in this repository and the runs of that day; not from task descriptions. Stages: **I** implemented, **R** independently
reviewed, **M** merged, **P** published as an immutable artifact, **A** adopted (a consumer's operational path calls
the published artifact), **V** operationally verified (a real run is recorded), **D** duplicates retired or justified.
A stage is named only when its evidence exists; "open" names what is missing. Milestone M027 unless stated. Rows
corrected on 2026-12-22 (#781) from this repository's pins and the tags the review of #780 read; what this repository
cannot show is said so.

| Capability | Repository | Task | Reached | Evidence of adoption and operation | Open |
|---|---|---|---|---|---|
| Secret-store client `doku-secrets` 0.1.0 | `doku-automation/doku-secrets-sdk` | TASK-050, TASK-051 (M018) | I R M P A V | `scripts/secrets.py` imports it; every credentialed Make target runs through it (the k3s plan and apply and the NetBox synchronisation of 2026-12-07) | D: what the 305-line wrapper still implements itself is not audited; no release page for v0.1.0; 0.2.0 prepared, untagged (#786) |
| Inventory and reconciliation `doku-netbox` 0.2.1 | `doku-automation/doku-netbox-sdk` | TASK-053, TASK-061 (M018) | I R M P A V | `scripts/netbox-sync.py` (timer every 15 minutes; applied runs of 2026-12-07), three Windmill scripts, the disposable-VM leases (`lab-disp-01` created 2026-12-07) | no release pages for v0.2.0 and v0.2.1; the equivalence test's golden file is stale and outside Validate |
| The same, 0.3.0: observed, not observed, confirmed absent | `doku-automation/doku-netbox-sdk` | TASK-117 | I R M (tagged 0.3.0 on 2026-12-07) | none yet; the interim filter in `scripts/netbox-sync.py` (`unobserved_guests`, `observed_only`) stands in until the release is consumed, then it is removed (expiry: the change that pins 0.3.0, #782) | P: not read from this repository; A V D (#782); 0.4.0 prepared after it, untagged (#786) |
| Plane client `doku-plane` 0.3.0 | `doku-automation/doku-plane-sdk` | TASK-063 (M017) | I R M P A | none since TASK-126 (pin and tooling removed) | retired with Plane (TASK-126); package versions kept; repository archived since 2026-12-09 ([decommissioning](/docs/guides/plane-decommissioning#after-the-merge-the-leads-five-live-steps), step 4) |
| OpenTofu modules v1.6.0 in every root (#820) | `doku-automation/doku-tofu-modules` | TASK-057, TASK-058 (M018, M019), WP #350 to #353 | I R M P (A and V for v1.6.0: after the lead's plans) | v1.6.0 is pinned in every root by #820; A and V here are the earlier releases' (v1.4.0, v1.5.0 for `kiosk`, v1.3.0 for the container roots), at every live VM root but `pve-management-control`, `home-assistant` and `ci-disposable`, each pinned by commit: `ci-runner` applied on 2026-12-10 (plan without changes); `dns`, `phase`, `authentik`, `observability`, `storage`, `k3s`, `postgresql`, `deploy-runner` and `validation-guest` planned against the live state on 2026-12-10 with no change, every former address moved; `ci-runner-pool` not applied, `disposable-vm` per request; since then `agent-compute`, `kiosk` and the container roots `edge`, `vaultwarden` and `media` (WP #354) | open: v1.6.0 is adopted and verified only by the lead's plans of the sixteen roots, recorded on #820 (expected: no change, the baseline's image-file replacement in `phase`, `observability` and `k3s`, and `vaultwarden-plan` refused by the container guard, #597); D: `terraform/modules/headless-vm` is still the source of the legacy root `pve-lab-k3s` |
| Collection `doku.infra` v0.3.0 (#830; v0.2.0 before) | `doku-automation/doku-ansible-collection` | TASK-060 (M018), WP #355 to #357, #830 | I R M P (A for v0.3.0: after the lead's dry runs; v0.2.0 was applied) | `ansible/requirements.yml` pins the release archive; seventeen playbooks use its roles: `headless_baseline` in thirteen playbooks and two local roles, `internal_resolvers` in six playbooks, `forgejo_runner` in three, `nfs_server` and `guest_base` in one each | V: no run since adoption is recorded per playbook; D: the other local roles against the collection: [inventory](/docs/investigations/local-ansible-roles-against-the-doku-infra-collection) |
| Renovate presets v1.3.0 | `doku-platform/renovate-config` | TASK-054 (M017), #807 | I R M P A V | `renovate.json` extends `#v1.3.0` (#820; `#v1.2.0` before); the CronJob opened four pull requests on 2026-12-07 | the Python SDKs extend `python-sdk#v1.1.0`, the collection v1.0.0, `doku-tofu-modules` is unpinned (as the review of #780 read them); the four pull requests were unreviewed on 2026-12-07 |
| CI image `ci-base` 1.0.0 | built from `services/ci-images/base` | TASK-113 | I P A V | every CI job runs in it | pinned by digest in the runner configuration; rebuilt by workflow not yet (the operator revokes the old package token first) |
| Shared engineering toolkit `doku-engineering` | `doku-platform/doku-engineering` (on Forgejo since 2026-12-07, public) | TASK-110 | I R M (tagged 0.1.0) | none | 0.2.0 prepared (changelog dated 2026-12-23), untagged; 0.1.0 was never uploaded; 0.1.0 reviewed in three rounds (release notes, the one release check, convention checks, templates) and tagged; no package, no consumer has adopted it. Known duplicate it removes: `sdk_release_check.py` in four copies with three contents (the review of #780) |
| Release pages and notes | every repository | TASK-110 | modules and collection: I P | their release pages carry the changelog entry | the three Python SDKs have five tags and **no release page**; generated by the toolkit's command, applied without touching tags or artifacts |
| Repository presentation | every repository | TASK-108, TASK-110 | partial | topics on all seven repositories and the description of this one set on 2026-12-07 | no `SECURITY.md` and no pull request template anywhere; READMEs not yet corrected against the audit (part 3); quick starts not run in clean environments |
| Documentation publication to Wiki.js, Forgejo external wiki | this repository | TASK-111 | I R | none yet | M in the merge gate; the live sequence, the rendered pages and the External Wiki links (none set on Forgejo today) |
| OpenProject as the operational backlog | this repository | TASK-092, TASK-094 to TASK-098 (M025) | deployed (TASK-092); structure and migration tooling I R M | 64 of 106 structure objects created on 2026-12-07 | the rest of the structure, the migration run, native MCP, lead and worker use, cutover, Plane's retirement |
| CI performance reporting | this repository | TASK-112 (M024) | merge gate: I R M A V | every gate run writes a report and pushes its metrics to VictoriaMetrics (runs of 2026-12-07) | Forgejo workflows and the SDK repositories have no shared report; no dashboard, no baseline comparison, no benchmarks; the four slowest test steps made two to four times faster are in the gate |
| Engineering quality contract | this repository | TASK-108 | none | none | the decision record and the standards; this table is its first part |
| Consumer-adoption audit | this repository | TASK-109 | audit done (investigations of 2026-12, parts 1 to 4) | module pins by commit, the runner root on the module | the D column above; the check against reappearance exists for the module and the collection only (`tests/collection-adoption.py`) |

Organizations `doku-automation` and `doku-platform` were created private on 2026-12-04 and made **public** on the
same day, after the audit below.

## Visibility and licensing policy

Operator's decision (2026-12-04): reusable DokuLab SDK repositories are open source, and the `doku-automation`
and `doku-platform` organizations are public.

- **In scope for public visibility**: generic, reusable libraries, OpenTofu modules, Ansible collections,
  automation tools, CI configuration and dependency presets. **Not in scope**: environment-specific repositories
  with live inventory, state or deployment values beyond what `homelab-iac` already publishes; personal
  projects outside the automation ecosystem; anything from the operator's employer (never in DokuLab at all).
- **Licence**: MIT for every program repository (`LICENSE`, `license = "MIT"` in the package metadata).
- **Audit before a repository becomes public** (the lead, recorded here). It covers every branch, tag and pull
  request ref (a mirror clone), checked with gitleaks over the full history; every finding is reviewed against
  the exact content and is never suppressed unread. It also covers the commit identities, a content search for
  private addresses, hardware addresses, serial numbers, e-mail addresses and employer names, the pull request,
  issue, comment and release text, the release assets, and the CI workflows (secrets only in tag-triggered
  release jobs).
- **New repository**: created private, made public by the lead after the same audit once it has its README,
  licence and CI. It needs no further operator approval when it is clean and in scope.
- **CI**: validation stays credential-free; a public repository's pull-request workflows run on the organization
  runner without secrets (Forgejo gives fork pull requests no secrets); publication credentials are read only by
  `v*` tag workflows, and `v*` tags are protected.
- Audit 2026-12-04 (six repositories: doku-secrets-sdk, doku-netbox-sdk, doku-tofu-modules,
  doku-ansible-collection, doku-plane-sdk, renovate-config). Result:
  - gitleaks over all refs: 2 findings, both synthetic base64 test values in doku-secrets-sdk tests; the strings
    decode to `synthetic-…`.
  - Private-key matches in doku-tofu-modules are a literal `mock` placeholder in tests.
  - Commit identities are `claude-worker@agents.invalid`, the `doku-code` no-reply address, and the project
    address already on 357 public `homelab-iac` commits.
  - Addresses are documentation ranges (192.0.2.0/24), the disposable slots, or k3s ranges already public in
    `homelab-iac`. Two Proxmox MACs in doku-netbox-sdk tests are already in `homelab-iac/tests/netbox.py`.
  - The PR, issue, comment and release text (10 objects) holds no sensitive content.
  - Every repository has the MIT licence.
  - Anonymous clone answers 200 and anonymous push 401.

## Package dependencies

`doku-netbox` and `doku-plane` take tokens from their caller; neither depends on `doku-secrets`. Consumers wire
them: `doku-secrets run /netbox -- doku-netbox plan`. The first operational workflow (M019) depends on
`doku-secrets`, `doku-netbox` and the headless-vm module.

## Milestones and waves

| Program | Milestone | Outcome | Wave |
|---|---|---|---|
| M01 | [M016](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M016-engineering-orchestration-and-the-modular-platform-program.md) | orchestration, worker isolation, durable assignments | 0 |
| M02 | [M017](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M017-engineering-infrastructure-forgejo-organizations-package-pub.md) | organizations, CI and publication, Renovate, Plane | 1 |
| M03 | [M018](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M018-automation-sdk-foundation.md) | secrets and NetBox SDKs, modules, collection, runtime, engine | 1–2 |
| M04 | [M019](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M019-first-operational-workflow-a-disposable-linux-vm-end-to-end.md) | disposable VM end to end | 2 |
| M05 | [M020](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M020-independent-sandbox-consumer.md) | sandbox consumer | 2–3 |
| M06 | [M021](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M021-incremental-homelab-adoption-of-the-sdks.md) | homelab adoption without replacement | 2–3 |
| M07 | [M022](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M022-advanced-infrastructure-engineering.md) | catalog, promotion, topology, recovery exercises | 3+ |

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
4. A work item created through the Plane API appears on the program board with its dependency (Plane, before the
   cutover; on OpenProject the demonstration of TASK-097 takes its place).
5. One command produces a monitored disposable VM and removes it again (M019).
6. The sandbox repository runs scenario 5 with published artifacts only (M020).

## Documentation portal

Each repository owns its documentation; Wiki.js (`wiki.doku-lab.net`) is the one place where it is read
([guide](/docs/guides/wiki), TASK-088). Evaluation of the repositories other than homelab-iac (2026-12-05):

- The wiki has one Git storage target, so all repositories have to arrive in one branch. Options: (a) extend
  homelab-iac's export to read each SDK repository at its release; (b) a dedicated publication repository assembled
  by its own CI; (c) one wiki storage target per repository (the site's storage
  settings hold one Git target, as `wiki-admin.py` reads them: not available without a second site).
- Chosen: (a), implemented. The registry above is the list: a repository whose status column has `public` as one of
  its parts and whose version names a tag and its full commit (`vX.Y.Z (commit <40-character hash>)`) is cloned at that tag,
  anonymously, by the export on homelab-iac's `main`, after checking that the tag still points at that commit. Its
  tracked Markdown goes to `repositories/<name>/`, each page with repository, commit and tag. The job token of
  homelab-iac is not needed for this, since every program repository is public (audit above). A row that is not
  public, or names no tag, is skipped and named in the export's output; a public row whose tag cannot be read, or no
  longer points at the pinned commit, stops the export (left out, its pages would be deleted at the next pull).
  On 2026-12-22: doku-secrets-sdk v0.1.0, doku-netbox-sdk v0.2.1, renovate-config v1.1.0, doku-tofu-modules v1.5.0,
  doku-ansible-collection v0.2.0, doku-plane-sdk v0.3.0; doku-engineering names no pinned tag yet; dokulab-sandbox is
  not created.
- A release reaches the portal when its registry row is updated. That change of `docs/` runs the export: no new
  trigger, credential or repository. Not chosen: (b) adds a repository, a workflow and a token for what one script
  already does.


Forgejo 17.0.1 (TrueNAS app; its migration is a separate, later plan), ci-runner-01 (Podman jobs, capacity 2),
k3s (3 servers, about 9 GiB memory headroom on 2026-12-04), shared PostgreSQL, Garage S3, Phase, Traefik,
Authentik. Measured placement and capacity: [handoff](/docs/handoff).

## Constraints

ADR-021 boundaries, ADR-020 placement, ADR-017 sign-on, no environment data in SDKs.

## Security and recovery

- Workers have no infrastructure credential (TASK-048); the lead injects secrets only through the secret-store
  client. The OpenProject worker account's token reaches worker sessions only after the permission boundary is verified ([structure guide](/docs/guides/openproject-structure#permission-checks-with-each-roles-token), step 7: 0 unexpected and 0 unconfirmed, the rows it names confirmed, the lead's explicit decision about the shared Unix account) and then by the lead's decision (TASK-096). Decided on 2026-12-08 (TASK-096): the conditions hold and the token stays unissued while worker sessions share one Unix account and one OpenProject account.
- Bot accounts have the smallest scopes; their tokens live in Phase; package publication uses an
  organization secret that only tag-triggered jobs read.
- SDK repositories are recoverable from any clone; packages are rebuilt from tags. OpenProject's database is on the
  shared PostgreSQL cluster, backed up daily by pgBackRest into Garage since 2026-12-07 (as the handoff states: the
  first full backup and a restore drill on a fresh disposable VM passed; a restore to a chosen point in time, the key
  recovery and the bundle's copy outside the homelab are still open, TASK-070); its
  attachments are in the Garage bucket `openproject-attachments`, which nothing backs up yet, and nothing
  OpenProject-specific is scheduled ([OpenProject guide](/docs/guides/openproject#backup), ADR-030). Until TASK-070
  closes, `make openproject-export` is part of the lead's loop (`make openproject-cycle` warns after 24 hours without
  one): a readable copy of the work packages, without journals or attachment contents, not a backup. Plane's final state is
  its recovery archive (TASK-126).

## Adoption procedure

Pin the exact version; run the consumer's offline tests; for infrastructure code, plan before and after and
require an identical plan; adopt one consumer path at a time; keep the previous version installable for
rollback.

## Blockers

- Bot accounts: the stored admin token has `read:admin` but not `write:admin`; creating users needs `write:admin` (TASK-049): operator.
- Worker sessions need the worker account's Claude Code login (TASK-048): operator.
