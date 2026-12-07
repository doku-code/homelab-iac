---
title: 'Engineering audit 2026-12, part 1: repository architecture, SDK adoption and duplicate implementations'
description: Inventory, six-stage adoption matrix, libraries without consumers, duplicate implementations and ownership boundaries of the DokuLab packages against homelab-iac, 2026-12-07.
published: true
tags:
- investigation
- current
- audit
- sdk
- architecture
- adoption
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# Engineering audit 2026-12, part 1: repository architecture, SDK adoption and duplicate implementations

> **ID:** INV-engineering-audit-2026-12-part-1-repository-architecture-sdk · **Type:** investigation · **Status:** current · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [2a5197db3953](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/2a5197db395331de5ab66847c96737ae98f29031/docs/investigations/engineering-audit-2026-12-part-1-repository-architecture-sdk.md) · `docs/investigations/engineering-audit-2026-12-part-1-repository-architecture-sdk.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/engineering-audit-2026-12-part-1-repository-architecture-sdk.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [TASK-107 — Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt.md) · [TASK-051 — homelab-iac adopts doku-secrets: scripts/secrets.py becomes a thin consumer of the pinned package](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-051-homelab-iac-adopts-doku-secrets-scripts-secrets-py-becomes-a.md) · [TASK-053 — homelab-iac adopts doku-netbox: netbox-sync and the autosync timer use the pinned package](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-053-homelab-iac-adopts-doku-netbox-netbox-sync-and-the-autosync.md) · [TASK-056 — Plane as the program's task interface: API integration for tasks, dependencies, boards and agent assignments](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-056-plane-as-the-program-s-task-interface-api-integration-for-ta.md) · [TASK-057 — doku-tofu-modules: the headless-vm OpenTofu module as a versioned Git-tagged module](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-057-doku-tofu-modules-the-headless-vm-opentofu-module-as-a-versi.md) · [TASK-058 — First operational workflow: provision a disposable Linux VM from one CLI](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-058-first-operational-workflow-provision-a-disposable-linux-vm-f.md) · [TASK-059 — Independent sandbox consumer repository using only published artifacts](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-059-independent-sandbox-consumer-repository-using-only-published.md) · [TASK-060 — Ansible collection doku.infra: generic roles as a versioned collection](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-060-ansible-collection-doku-infra-generic-roles-as-a-versioned-c.md) · [TASK-097 — Cutover to OpenProject as the one operational backlog, lead scheduling through it, and the live acceptance scenario](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-097-cutover-to-openproject-as-the-one-operational-backlog-lead-s.md)

A read-only audit for TASK-107, covering directive sections 4, 7, 8, 9 and 10. It assesses only and reconciles nothing. Worker 1, finding prefix A1.

## 1. Summary

Six program repositories exist: five in `doku-automation` and one in `doku-platform`. The sandbox, `doku-automation-runtime`
and `doku-deployment-engine` don't exist. Every package is published and installs from the registry with homelab-iac's
hash pins. A production path in homelab-iac imports each one. Adoption is real for the secrets client, the NetBox SDK and
the Ansible collection, and partial for the OpenTofu modules. It doesn't matter for the Plane SDK: the operator is
replacing Plane with OpenProject, but the SDK's consumer code (about 6,000 lines in homelab-iac) and a broker unit remain.

Most important findings:
1. **A1-01**: The program registry is the one page meant to state the actual state. It is wrong in five of its seven
   rows (versions, publication, consumers), and the wiki export reads release tags from it.
2. **A1-02**: doku-plane 0.3.0 is adopted, but its domain is obsolete (M025). `plane-broker.timer` isn't active, yet the
   unit, the Windmill schedule and about 6,000 lines of consumer code remain, and nobody has decided to retire them.
3. **A1-03 to A1-05**: The published `headless-vm` module has no applied consumer. Generic mechanism is implemented
   repeatedly in homelab-iac: six read-only Proxmox API clients, a NetBox allocation in Windmill that has diverged from
   `doku_netbox.allocation.next_free`, five copies of the metrics push with a hard-coded endpoint, and the VM resource
   body inline in 14 OpenTofu roots.

## 2. What was inspected

| Repository | Commit | Tags (commit) |
|---|---|---|
| `Homelab/homelab-iac` | `55ed1df5ea` (this clone: the pack's `3d1e123ce0` plus five NetBox and watchdog commits) | none |
| `doku-automation/doku-secrets-sdk` | `a1c70bc` | v0.1.0 (`d161b01`) |
| `doku-automation/doku-netbox-sdk` | `9f332b1` | v0.2.0 (`3fd4817`), v0.2.1 (`9f332b1`) |
| `doku-automation/doku-tofu-modules` | `15582e4` | v1.0.0 (`a13b0a5`), v1.1.0 (`5b913eb`), v1.2.0 (`15582e4`) |
| `doku-automation/doku-ansible-collection` | `3fc7734` | v0.1.0 (`3fc7734`) |
| `doku-automation/doku-plane-sdk` | `0ce9d76` | v0.1.0 (`7002047`), v0.3.0 (`0ce9d76`) |
| `doku-platform/renovate-config` | `ced0678` | v1.0.0 (`0fc8fce`), v1.1.0 (`ced0678`) |

Pack files used: `REVISIONS.txt` and `forgejo/*` (repository objects, releases, tags, pull requests, `actions_tasks`,
`packages_*.json`). Also `runtime/python-and-collections.txt`, `runtime/systemd-user-units.txt` and `DIRECTIVE.md`.

Checks run for this audit, all public and anonymous:
- Forgejo's organization repository lists and the `doku-code` package list. The sandbox, runtime and engine repositories
  are absent; the container `ci-base` 1.0.0 is present.
- `git ls-remote` of doku-tofu-modules. Tags v1.0.0, v1.1.0 and v1.2.0 point to `a13b0a5`, `5b913eb` and `15582e4`, which
  match the pack. The registry names a commit only for v1.0.0, and it matches.
- A throwaway venv installed `requirements-doku.txt` with `--require-hashes --no-deps --only-binary :all:`.
  `doku-secrets --help`, `doku-netbox --help` and `doku-plane --help` all ran.
- The collection asset's SHA-256 matches `ansible/requirements.yml` (`949e3f73…`).

Not inspected:
- Windmill's deployed scripts and schedules, NetBox, Plane and journald.
- The workstation's unit files as installed after the pack was taken.
- Branch protection (part 2) and documentation quality (part 3).
- The vendored agent harness (`tools/agent-harness`, 0.1.0, vendored 2026-11-14), which I only listed because it is the
  operator's separate project.

## 3. Inventory

| Repository / artifact | Purpose (verified) | Org, visibility, licence | Public interface | Tagged / released / published | Declared deps | CI | Maturity | Deprecation |
|---|---|---|---|---|---|---|---|---|
| homelab-iac | infrastructure consumer | Homelab, public, **no LICENSE file** | Make targets, scripts | no tags, no releases, 0 packages | `requirements-*.txt`, `collections/requirements.yml`, `ansible/requirements.yml` | validate, deploy, harness-docs-validate, harness-wiki-publish, publish-ci-base (main only, runner `homelab-iac`) | live | none |
| doku-secrets-sdk → PyPI `doku-secrets` | Phase and recovery-bundle access; `run` with path-scoped environment | doku-automation, public, MIT | `doku_secrets` (`__all__`: load, secret_env, set_secrets, recovery_export, run, …), CLI `doku-secrets` | tag v0.1.0; **no release object**; package 0.1.0 (2026-12-04 15:56, release job success) | none at runtime | ci (test), release (tag) | adopted | none |
| doku-netbox-sdk → `doku-netbox` | NetBox plan/apply from snapshots, allocation check, next free, leases | public, MIT | `doku_netbox` (Config, Planner, apply_plan, allocation, leases, observe), CLI `doku-netbox` (discover from a recording, plan, apply, allocation-check, next-free, lease-*) | tags v0.2.0, v0.2.1; no release objects; packages 0.2.0, 0.2.1 (0.1.0 is in the CHANGELOG but was never published) | pyyaml | ci, release (job `publish`) | adopted | none |
| doku-tofu-modules (Git tags) | `headless-vm` and `headless-vm-disposable` (identical apart from `prevent_destroy`; drift-checked) | public, MIT | module variables, output `vm`, address `proxmox_virtual_environment_vm.this` | tags and releases v1.0.0, v1.1.0, v1.2.0 (no assets, none needed) | bpg/proxmox 0.112.0, exact | ci (`checks`), release | partially adopted | none |
| doku-ansible-collection → `doku.infra` | roles `headless_baseline`, `guest_base`, `nfs_server` | public, MIT | role argument specs | tag v0.1.0; release with asset `doku-infra-0.1.0.tar.gz`; not in the package registry (asset only) | none | ci (`check`), release; `verify` on push: 2 failures, 1 success | adopted | none |
| doku-plane-sdk → `doku-plane` | Plane client, sync, events, broker, worker protocol | public, MIT | `doku_plane`, CLI `doku-plane` (worker, broker, program, …) | tags v0.1.0, v0.3.0; no release objects; packages 0.1.0, 0.3.0; **0.2.0 is in the CHANGELOG (line 154) but was never tagged or published** | none | ci, release | adopted, domain being replaced | **obsolete in practice (M025), not marked** |
| renovate-config | presets `default` and `python-sdk`; onboarded repositories | doku-platform, public, MIT | presets by tag | tags v1.0.0, v1.1.0; no releases | n/a | **no `.forgejo/workflows`, no CI runs** (`validate.sh` exists, nothing runs it) | in use | none |
| container `doku-code/ci-base:1.0.0` | job image of every runner label | owner `doku-code` (a user, not an organization), public | image | published by `publish-ci-base.yml` (manual dispatch) | node:22 by digest, Infisical CLI, gitleaks | dispatch only | in use | none |
| doku-automation-runtime, doku-deployment-engine | named in directive §4 and M018 | — | — | **don't exist** (organization listing) | | | | |
| dokulab-sandbox (TASK-059) | independent consumer | — | — | **doesn't exist**; TASK-059 is `planned` | | | | |

The registry (`docs/architecture/dokulab-program.md:151-157`) compared with what exists:

| Row | Registry claims | Found | Differs |
|---|---|---|---|
| doku-secrets-sdk | "0.1.0 merged, not published"; consumer "homelab-iac (planned)" | 0.1.0 is published; it is pinned and run by `scripts/secrets.py`, by `$(DOKU_SECRETS)` (11 Make recipes) and by `plane-broker.service`; TASK-051 is completed | **yes**: publication and consumer differ, and the row names no tag and commit, so the wiki export skips it |
| doku-netbox-sdk | v0.2.1 published; consumers netbox-sync and disposable-vm | same | no |
| renovate-config | v1.0.0 | v1.1.0 exists; homelab-iac and the secrets, netbox and plane SDKs extend it | **yes**: the wiki exports v1.0.0 |
| doku-tofu-modules | v1.0.0; consumer "disposable-vm root, in progress" | v1.2.0; consumers disposable-vm (v1.2.0) and ci-runner-pool (v1.1.0, never applied) | **yes** |
| doku-ansible-collection | consumer "homelab-iac (planned)" | 12 playbooks use it; TASK-060 is completed | **yes** |
| doku-plane-sdk | "in development"; consumer "lead session" | 0.3.0 is published and pinned; Plane is being replaced by OpenProject | **yes** |
| dokulab-sandbox | planned, not created | not created | no |
| (no row) | — | container `ci-base` 1.0.0, consumed by every runner label | **row missing** |

## 4. Adoption matrix

Stages: (1) implemented; (2) independently reviewed and validated; (3) published; (4) adopted by an intended consumer,
shown as the pin and then the runtime path; (5) operationally verified; (6) redundant implementation retired or justified.

| Artifact | 1 | 2 | 3 | 4 adopted (pin → runtime path) | 5 operationally verified | 6 retired / justified |
|---|---|---|---|---|---|---|
| doku-secrets 0.1.0 | src, 218-line api | review in TASK-051 evidence; CI test green | registry 0.1.0; hash-verified install (own check) | `requirements-doku.txt:10` → `scripts/secrets.py:31-47` (all Phase and recovery reads) and `Makefile:928` `$(DOKU_SECRETS)`; units `netbox-autosync.service` (through the script) and `plane-broker.service` (CLI) | TASK-051 Live row: an autosync run on the new script, with a `journalctl` reference | **partial**: `scripts/secrets.py` remains as a wrapper for Infisical and the operator commands (justified in its docstring). The configuration is duplicated between `doku-secrets.toml` and `scripts/secrets.py:55-63`; `tests/secrets.py` keeps the two equal |
| doku-netbox 0.2.1 | yes | review (TASK-052/061), CI | yes | `requirements-doku.txt:20` → `scripts/netbox-sync.py:51-57` → `make netbox-autosync` (`Makefile:2863`), started every 15 minutes by `netbox-autosync.timer`. `scripts/disposable-vm.py` calls the `doku-netbox` CLI for leases | TASK-053 evidence: an unattended 18:30 autosync applied; TASK-058 has a live disposable run. TASK-053 is still `in-progress` | **partial**: the old script stays as a test fixture (`tests/fixtures/netbox/netbox-sync-d846c79.py`), justified by the equivalence test. Windmill's `f/netbox/next_free.py` duplicates `next_free` (A1-04) |
| tofu `headless-vm` | yes | review-057 (TASK-057) | tags v1.0.0 to v1.2.0 | `terraform/stacks/ci-runner-pool/main.tf:21` (v1.1.0) only; that root is marked `unapplied: true` (`services/netbox/inventory.yaml:445`) | **no evidence** (never applied) | **not retired**: the local `terraform/modules/headless-vm` is identical to v1.0.0 apart from file layout, and `deploy-runner` (live) and `pve-lab-k3s` still use it |
| tofu `headless-vm-disposable` | yes | review (TASK-083) | v1.2.0 | `terraform/stacks/disposable-vm/main.tf:20` (v1.2.0) → `make disposable-vm-up` → `scripts/disposable-vm.py` | TASK-083: two live runs on v1.2.0 (apply in 39 s); TASK-058 is completed | nothing to retire (new capability) |
| `doku.infra` 0.1.0 | yes | review; 2 blockers fixed (TASK-060) | release asset; SHA-256 matches the pin | `ansible/requirements.yml` (sha256 and files_sha256) → `make collections` (`Makefile:115`), which every live target runs; 12 playbooks use `doku.infra.*` | TASK-060: `configure-storage.yml --check --diff` on storage-01 showed no difference under the collection. **No real (non-check) run is recorded** | **retired**: the former roles were removed in `8457fd32e1`; `tests/collection-adoption.py:252` guards against their return |
| doku-plane 0.3.0 | yes | reviews (TASK-063, review-056d) | 0.3.0 | `requirements-doku.txt:16` → `scripts/plane_api.py` (the only importer) → `plane-task.py`, called by `scripts/agent-worker.sh` events and the Make `plane-*` targets. Windmill's `f/plane/reconcile.py` installs the pin | TASK-056 has live reconciliations on 2026-12-04 and 2026-12-05. **`plane-broker.timer` isn't among the active timers** (`runtime/systemd-user-units.txt`); its unit file is present | n/a: the domain is being replaced (TASK-056 evidence of 2026-12-05, M025) |
| renovate presets v1.1.0 | yes | none recorded | tag | `renovate.json:3` (`#v1.1.0`) → the Renovate CronJob in k3s (`services/renovate/cronjob.yaml`) | one Renovate pull request merged (doku-secrets-sdk, "pin dependencies", author `doku-renovate`); homelab-iac shows 0 PRs | n/a |
| `ci-base` 1.0.0 | `services/ci-images/base/Dockerfile` | no review recorded | container registry | every label in `ansible/playbooks/configure-ci-runner.yml:50-91`, by **tag, not digest** | runner jobs run (`actions_tasks` show success) | n/a |

Stage 5 still needs live proof for two artifacts. For the collection: a real run of one playbook with the release, such as
the log of the next `make storage-configure`. For ci-runner-pool: an apply. Both are questions for the lead (section 9).

## 5. Libraries without a real consumer

| Library | Classification | Reason |
|---|---|---|
| doku-plane-sdk (0.3.0) | **obsolete** (pending the TASK-097 cutover) | it has a consumer, but the operator is replacing Plane (M025) and no further Plane work is planned (TASK-056 evidence, line 31) |
| `headless-vm` module (published) | **awaiting an established consumer** | its only consumer root has never been applied, and the live consumer `deploy-runner` still uses the local copy |
| `doku.infra.guest_base` | **candidate for consolidation** | a 19-line role that overlaps `headless_baseline`: both install ca-certificates, curl and qemu-guest-agent and set the hostname. One playbook uses it (`configure-guests.yml`) |
| `doku-netbox` CLI `discover`/`plan`/`apply` | approved interface that homelab-iac doesn't use | homelab-iac calls the Python API through `netbox-sync.py`; the CLI path is meant for the sandbox, which doesn't exist |
| doku-automation-runtime, doku-deployment-engine, sandbox | not created | nothing to classify. Don't create them only to fill the roadmap |

None of these is "prematurely extracted": each has an intended consumer.

## 6. Duplicate implementation inventory

| # | Capability | Package side | homelab-iac side | Size | Diverged? | Runs today | Adoption must preserve |
|---|---|---|---|---|---|---|---|
| D1 | headless VM resource | doku-tofu-modules `modules/headless-vm` v1.2.0 (62 + 101 lines) | `terraform/modules/headless-vm` (75 + 70) | small | **yes, the package is ahead**: the local copy lacks `description` (v1.1.0) and `agent_timeout` (v1.2.0) and is otherwise identical to v1.0.0 | local copy: deploy-runner (live), pve-lab-k3s. Package: disposable-vm | the addresses `module.runner.proxmox_virtual_environment_vm.this` and `module.servers[...]`: swap the source with a no-change plan. Don't re-initialise the Stage A root pve-lab-k3s against the cluster |
| D2 | VM resource body inline | the same module | 14 roots with their own `proxmox_virtual_environment_vm`: ci-runner, authentik, storage, postgresql, dns, phase, observability, k3s, ci-disposable, pve-management-control, home-assistant, pve-lab-controller, pve-lab-workstations, deb13-monitoring | 14 × about 40 to 80 lines | each root diverges by design (profiles) | all live | `moved` blocks per root and identical plans. pve-management-control's state exists only on the workstation. Recommendation: adopt only in new roots or when a root is next changed, never as a sweep |
| D3 | NetBox next free address and VMID | `doku_netbox.allocation.next_free` (doku-netbox-sdk@9f332b1 `src/doku_netbox/allocation.py:129`) | `windmill/f/netbox/next_free.py:27` (54 lines), with its own paginated GET (`:11`) | small | **yes, the package is ahead** (details in A1-04) | Windmill (deployed state not verified) | Windmill can install the pinned wheel, as `f/plane/reconcile.py:70-73` already does |
| D4 | NetBox read client | `doku_netbox.client.NetBox` | three copies in `windmill/f/netbox/{next_free,list_roles,inventory_summary}.py` | about 15 lines each | not compared further | Windmill | same as D3 |
| D5 | read-only Proxmox API client | none: by design, doku-netbox reads recordings through the `observe.ProxmoxReader` protocol | `scripts/netbox-sync.py:122-151`, `scripts/disposable-vm.py:132-180`, `pve-discover.py`, `pbs-proxmox.py`, `media-audit.py`, `ci-runner-pool-preflight.py` | 6 × 20 to 50 lines | yes: netbox-sync accepts `insecure` and a CA file per source, while disposable-vm reads the token lazily and only GETs typed paths; timeouts are 30 s and 20 s | all | generic code that no package owns, implemented six times. One module in `scripts/` is enough; it doesn't need a package |
| D6 | job metrics push to VictoriaMetrics | none | `scripts/plane_broker.py:591-640`, `scripts/job-success-metric.py:14`, `windmill/f/plane/reconcile.py:40`, `windmill/f/wiki/freshness.py:41`, plus `disposable-vm.py` | 4 to 5 × about 20 lines | same metric family; the endpoint is hard-coded five times | all | the alert rule `AutomationJobStale`. Keep `job-success-metric.py` as the one workstation helper and pass the URL from one place |
| D7 | secrets entry point | `doku-secrets` CLI (`Makefile:928`) | `scripts/secrets.py` (287 lines) | medium | a wrapper, not a copy, but it imports non-public internals (details in A1-07) | both: about 94 of 105 `run /` recipe lines and `netbox-autosync.service` use the script; 11 recipes and `plane-broker.service` use the CLI | the recovery path (`store=recovery`) must stay runnable without Phase. Retire the Infisical branch once Infisical is gone (question Q3) |
| D8 | Plane broker policy and relay | `doku_plane.broker` (1,660 lines) | `scripts/plane_broker.py` (781), `plane_api.py` (882), `plane-sync.py` (1,440), `plane-task.py` (829), `plane_web.py`, `plane-pages.py`, `plane_views.py` and others (about 6,000 lines in all) | large | consumer composition, not copies. `plane_web.py` drives Plane's web session for the views and pages the SDK lacks | manual targets and agent-worker events; the timer isn't active | nothing to preserve once OpenProject is cut over; retire them together (A1-02) |
| D9 | S3 Signature V4 client | none | `scripts/garage-selftest.py`, imported by `scripts/plane-objects.py:89`; copies in `services/plane/mirror/` | — | the copies are byte-identical, enforced by `tests/plane-objects.py:563` | CronJob | **justified**: kustomize reads only files below its own directory |
| D10 | headless baseline packages | `doku.infra.headless_baseline` | `ansible/playbooks/configure-mgmt-control.yml:50,80`; `bootstrap-monitoring.yml:11` | small | n/a | mgmt-control, legacy monitoring | **justified** for mgmt-control, which bootstraps the controller that installs the collection. bootstrap-monitoring is legacy |
| D11 | headless VM module vs disposable VM module | two modules in doku-tofu-modules | — | 2 × 163 lines | identical apart from `prevent_destroy`, checked by `scripts/check-disposable-drift.sh` | — | **justified**: `prevent_destroy` can't be a variable |

Existing regression guards: `tests/collection-adoption.py` stops the former roles from returning to playbooks, and
`tests/renovate.py` checks that every root using the module is listed. Nothing stops a new local VM module body, Proxmox
client or NetBox client from appearing.

## 7. Ownership boundaries

| Where | What | Smallest correction |
|---|---|---|
| SDKs (all five) | no environment value found in `src/`, `modules/` or `roles/` (searched for site names, private ranges and `HOMEL`); the collection enforces this with `tests/policy/test_no_site_values.py` | none: keep |
| doku-plane-sdk `docs/plane-api.md` and the fake pinned to Plane CE 1.5.1 | specific to a product version, not to the site | none |
| homelab-iac `scripts/secrets.py:55-63` | Phase host, app and environment and the bootstrap paths duplicate `doku-secrets.toml` | make the script read `doku-secrets.toml` (one source) and drop the equality test |
| homelab-iac `scripts/secrets.py:46-47` | depends on non-public package internals | export `PATH_RE`, `dotenv_line` and `write_bundle` from doku-secrets, or stop using them |
| homelab-iac Windmill `f/netbox/*` | generic NetBox access and allocation logic | install the pinned doku-netbox in the script and keep only the role and cluster arguments |
| homelab-iac `scripts/*` (D5, D6) | the generic Proxmox read client and metrics push, repeated | one shared module each inside homelab-iac, not a new package |
| homelab-iac `terraform/stacks/*` (D2) | the generic VM body, inline | new roots use the published module; existing roots switch when next changed, with no-change plans |
| doku-tofu-modules consumers | modules pinned by `?ref=vX.Y.Z`, a movable tag (`.terraform.lock.hcl` covers providers only) | pin `?ref=<commit>` with the tag in a comment, the way `ansible/requirements.yml` pins by digest |
| runner labels | `ci-base:1.0.0` pinned by tag (`configure-ci-runner.yml:50`) | pin by digest |
| `renovate.json` of doku-ansible-collection and doku-tofu-modules | the collection extends the preset at `#v1.0.0`; doku-tofu-modules extends it **unpinned** | pin both at the current preset tag |

## 8. Findings

| Id | Severity | Class | Finding | Evidence | Remediation |
|---|---|---|---|---|---|
| A1-01 | high | verified | The registry is meant to state the actual state but is wrong in five rows: secrets is "not published", the collection and secrets consumers are "planned", tofu is at v1.0.0, renovate is at v1.0.0, and plane is "in development". It omits `ci-base`. As a result, the wiki export publishes stale tags and skips doku-secrets-sdk. | homelab-iac@55ed1df5ea `docs/architecture/dokulab-program.md:151-157,249`; `forgejo/packages_doku-automation.json`; tags in `REVISIONS.txt` | Correct each row with its tag and full commit, add `ci-base`, and add a test that compares the rows with `requirements-doku.txt` and the module refs |
| A1-02 | high | verified | doku-plane is adopted, but Plane is being replaced (M025). `plane-broker.timer` is installed but not active. The Windmill 15-minute reconcile and about 6,000 lines of Plane code remain, and nothing marks the SDK or the code as deprecated. | `runtime/systemd-user-units.txt` (plane-broker.timer is absent from the timer list); homelab-iac `tasks/TASK-056-*.md:31`; `windmill/f/plane/reconcile_every_15min.schedule.yaml`; line counts of `scripts/plane*.py` | Mark doku-plane-sdk and the Plane scripts deprecated now, retire them with the unit and the schedule in TASK-097, and archive the repository after the cutover |
| A1-03 | medium | verified | The published `headless-vm` has no applied consumer. Its only consumer, ci-runner-pool (v1.1.0), was never applied. The live deploy-runner root and pve-lab-k3s use the local copy, which lacks the v1.1.0 and v1.2.0 inputs. | homelab-iac@55ed1df5ea `terraform/stacks/ci-runner-pool/main.tf:21`, `services/netbox/inventory.yaml:445`, `terraform/stacks/deploy-runner/main.tf:21`, `terraform/stacks/pve-lab-k3s/main.tf:26`; TASK-057 is `in-progress` | Switch deploy-runner to the published module at v1.2.0 with a recorded no-change plan, then delete the local module. For pve-lab-k3s, first decide whether it is still live |
| A1-04 | medium | verified | Windmill's `next_free` re-implements `doku_netbox.allocation.next_free` and has diverged. It uses only the first range, doesn't match roles by id, doesn't validate `vmid_range`, and raises `KeyError` when rule keys (`proxmox_hosts`, `minimum`, `opentofu_root`) are missing or custom fields are null. | homelab-iac@55ed1df5ea `windmill/f/netbox/next_free.py:27-54`; doku-netbox-sdk@9f332b1 `src/doku_netbox/allocation.py:129-162` | Install the pinned doku-netbox in the Windmill script (as `f/plane/reconcile.py:70` does) and call `next_free` |
| A1-05 | medium | verified | homelab-iac has six read-only Proxmox API clients and five copies of the VictoriaMetrics push, each with the endpoint hard-coded. | `scripts/netbox-sync.py:122`, `scripts/disposable-vm.py:132`, `PVEAPIToken` in 4 more scripts; `scripts/plane_broker.py:591`, `scripts/job-success-metric.py:14`, `windmill/f/plane/reconcile.py:40`, `windmill/f/wiki/freshness.py:41` | One `scripts/` module per capability, with the endpoint from one variable; no new package |
| A1-06 | medium | verified | Consumers pin the published OpenTofu modules and the CI image by mutable tags (`?ref=v1.1.0`, `ci-base:1.0.0`), while Python and Ansible artifacts are pinned by hash. | `terraform/stacks/disposable-vm/main.tf:20`, `ci-runner-pool/main.tf:21`; `ansible/playbooks/configure-ci-runner.yml:50-91` | Pin the modules by commit and the image by digest |
| A1-07 | medium | verified | There are two secrets entry points with two configuration sources. The wrapper imports `doku_secrets.config.PATH_RE` and `doku_secrets.stores.dotenv_line` and `write_bundle`, none of which is in `__all__`. A refactor of doku-secrets within 0.x would therefore break every Make target that uses the wrapper. | `scripts/secrets.py:46-47,55-63`; `doku-secrets.toml`; doku-secrets-sdk@a1c70bc `src/doku_secrets/__init__.py:37-64` | Export those helpers or drop them, and make the script read `doku-secrets.toml` |
| A1-08 | medium | verified | Nothing records the six-stage lifecycle. TASK-053, 057, 061 and 063 stay `in-progress` while their packages run in production. TASK-051 and 060 are `completed` while a redundancy remains (D7, and D1 for the module). | status lines of `tasks/TASK-051`, `053`, `057`, `060`, `061`, `063` | Add the six stages as registry columns and close each implementation task at its stage |
| A1-09 | low | verified | doku-plane 0.2.0 is in the CHANGELOG but was never tagged or published, yet `scripts/plane_api.py:3` says the code was "written against doku-plane 0.2.0 as built". doku-netbox 0.1.0 is in the same state. | doku-plane-sdk@0ce9d76 `CHANGELOG.md:154`; `forgejo/packages_doku-automation.json` | Mark unreleased versions as unreleased in the CHANGELOGs |
| A1-10 | low | verified | renovate-config has no CI, so its `validate.sh` never runs. Repositories extend the presets inconsistently: the collection at `#v1.0.0`, tofu-modules unpinned, the others at `#v1.1.0`. | renovate-config@ced0678 (no `.forgejo/`, no actions tasks); `renovate.json` of each repository | Add a pull-request workflow that runs `validate.sh`, and pin every consumer at the same tag |
| A1-11 | low | verified | `ci-base` still installs the Infisical CLI, and `scripts/secrets.py` and `Makefile:22,195` keep Infisical paths. Nothing records whether Infisical is retired. | `services/ci-images/base/Dockerfile:10-13`; `scripts/secrets.py:122-147` | If Infisical is retired, remove it from the image and the wrapper (question Q3) |
| A1-12 | low | recommendation | `doku.infra.guest_base` overlaps `headless_baseline` almost entirely. | doku-ansible-collection@3fc7734 `roles/guest_base/tasks/linux.yml`, `roles/headless_baseline/tasks/main.yml` | Consolidate the two roles in the next collection release, keeping the rendered configuration equivalent |
| A1-13 | low | recommendation | No regression check stops a new local VM module, Proxmox client or NetBox client from appearing. | `tests/collection-adoption.py:252` covers roles only | Extend an existing test to search for `resource "proxmox_virtual_environment_vm"` outside an allow-list |
| A1-14 | low | verified | Cosmetic: homelab-iac is public but has no LICENSE file. The Python SDKs have tags but no release objects, while the modules and the collection have both. `ci-base` lives under a user account rather than an organization. | repository root; `forgejo/*_releases_limit_50.json`; Forgejo answers "user redirect does not exist" for `orgs/doku-code` | Decide on a licence, use one release convention, and move the image to `doku-platform` |

Count: 0 critical, 2 high, 6 medium, 6 low.

## 9. For the lead to verify live

- **Q1**: Is `plane-broker.timer` disabled on purpose, and is the Windmill schedule `f/plane/reconcile_every_15min` still
  enabled? Check with `systemctl --user is-enabled plane-broker.timer` and the Windmill schedule list.
- **Q2**: The pack shows `netbox-autosync.timer` with no next run (`NEXT -`). Is the timer active? Is the unit from
  `c4edd510f2`, with `ExecStartPost=… job-success-metric.py`, installed? Check with `systemctl --user list-timers` and
  `systemctl --user cat netbox-autosync.service`.
- **Q3**: Is Infisical still running or holding anything? If not, which store is `.local/secret-store` set to?
- **Q4**: Is `pve-lab-k3s` (Stage A) live, and which engine owns its state? The answer decides whether it switches to the
  published module or is retired.
- **Q5**: Has any playbook run for real (not with `--check`) with `doku.infra` 0.1.0 since 2026-12-04? A log of
  `make storage-configure` or `k3s-configure` would complete stage 5.
- **Q6**: Which Windmill scripts are deployed, and does the deployed `f/netbox/next_free` match the repository?

## 10. What works and should be kept

- Hash-pinned installation of the Python packages from their own index only (`requirements-doku.txt`, with
  `--require-hashes --no-deps`). The packages install without any checkout (verified here).
- `make collections`: it downloads the asset, checks its SHA-256 and FILES.json, and force-reinstalls it before every live target.
- Retirement backed by equivalence tests. The former Ansible roles were removed, with byte-identity tests and a playbook
  guard. The old NetBox script is kept as a fixture for the equivalence test.
- SDKs free of site values, which the collection enforces by test. The SDKs take tokens only from the caller.
- doku-tofu-modules: a byte-identical move, mocked `tofu test`, a drift check between the two modules, and null defaults
  so that a minor release plans no change.
- The disposable VM workflow (TASK-058 and TASK-083): the one path that uses three packages end to end, verified live.
