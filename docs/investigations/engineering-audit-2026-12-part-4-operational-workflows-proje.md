---
title: 'Engineering audit 2026-12, part 4: operational workflows, project management and obsolete integrations'
description: 'Audit part 4 (TASK-107): vertical workflow coverage, Windmill, task records as OpenProject will see them, the orchestration path, Plane and other obsolete integrations, human-facing acceptance.'
published: true
tags:
- investigation
- current
- audit
- workflows
- openproject
- plane
- orchestration
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# Engineering audit 2026-12, part 4: operational workflows, project management and obsolete integrations

> **ID:** INV-engineering-audit-2026-12-part-4-operational-workflows-proje · **Type:** investigation · **Status:** current · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [6b65e1ae2b2b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/6b65e1ae2b2b49184ddf2f4c673c469852ca349a/docs/investigations/engineering-audit-2026-12-part-4-operational-workflows-proje.md) · `docs/investigations/engineering-audit-2026-12-part-4-operational-workflows-proje.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/engineering-audit-2026-12-part-4-operational-workflows-proje.md)
>
> **Related:** [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [ADR-022 — Plane owns the work state of program tasks; Git keeps their definition (proposal)](/docs/decisions/adr-022-plane-owns-the-work-state-of-program-tasks-git-keeps-their-d) · [ADR-027 — OpenProject Community Edition replaces Plane as the operational project-management system](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio) · [M025 — OpenProject replaces Plane: native MCP, project hierarchy and work packages as the operational backlog](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M025-openproject-replaces-plane-native-mcp-project-hierarchy-and.md) · [M027 — Engineering assurance: verified SDK adoption, shared engineering standards, documentation publication and CI performance](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M027-engineering-assurance-verified-sdk-adoption-shared-engineeri.md) · [TASK-107 — Engineering audit baseline of 2026-12: repositories, SDK adoption, duplicates, packaging, documentation, CI performance, workflows and OpenProject](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-107-engineering-audit-baseline-of-2026-12-repositories-sdk-adopt.md)

Read-only audit by a worker session (claude-worker, claude-opus-5-5) for TASK-107, directive sections 27 (Plane
part), 39, 40 and 41. Nothing was changed except this document. Citations are `homelab-iac@b368d52b4a <path>:<line>`
unless another repository or a pack file is named.

## 1. Summary

Two of the fourteen vertical workflows have recorded end-to-end operational evidence and run without the lead: the
NetBox autosync and Kubernetes application deployment via Argo CD. The disposable VM, the flagship workflow, worked
four times on 2026-12-04/05, but its last two live runs on current code were refused at a new gate, and the fix has not
been run live. Backup and restore is on paper: no guest backup job, no database backup on `main`, no restore ever shown.
Plane-based orchestration was built, reviewed and never carried traffic. All 32 worker relay spools are empty, the broker
timer is not active and the Windmill reconcile schedule is committed disabled. In practice the lead finds work in `tasks/`
and hands it out through briefs. The OpenProject migration tool runs offline and maps 112 records cleanly, but its input
is damaged.

Most important findings:
1. **A4-01** Twelve task records hold their evidence as one YAML list item per character (up to 929 items). The
   migration renders each character as its own bullet in the work package.
2. **A4-02** Backup and restore has no operational evidence. PostgreSQL backups are on an unmerged branch, PBS is not
   installed, and no restore of any service is recorded.
3. **A4-03** The orchestration of directive section 40 does not exist yet: OpenProject scheduling and the MCP are
   `planned` (TASK-096, TASK-097), and the Plane path it replaces was never used by a worker.

## 2. What was inspected

| Source | Commit / file | Notes |
|---|---|---|
| homelab-iac (my clone = lead's current main) | `b368d52b4a` (2026-12-07) | 95 commits ahead of the pack's `3d1e123ce0`; holds the OpenProject tooling |
| Evidence pack | `/srv/agent-work/.audit-20261207/` | `runtime/systemd-user-units.txt`, `runtime/python-and-collections.txt`, `forgejo/*` (actions tasks, wiki pages, packages, branches) |
| SDK repositories | pack `repos/doku-automation/*` at REVISIONS.txt | release workflows only (`.forgejo/workflows/release.yml`) |
| Offline tools run | `scripts/openproject-migrate.py plan --prefix scratch- --no-plane-export`, `scripts/program-board.py --check` | no credential; plan: 112 records, 110 relations, 0 problems |
| Worker area as `claude-worker` | `/srv/plane-relay/spool/*`, `/srv/agent-work/*/.plane` | file listing only |

Not inspected (no credential): Plane's and OpenProject's content, Windmill's deployed scripts and schedules,
NetBox, live timers beyond the pack's snapshot, PBS, Garage, the k3s cluster. I was not permitted to read
`.infisical.json` or `scripts/secrets.py`, so their contents are not quoted.

## 3. Workflow coverage matrix (directive section 39)

Rating: **E2E** = usable end to end by an operator who did not build it (guide plus recorded live run);
**lead** = works, but only the lead knows the path or holds the inputs; **partial**; **paper**.
Every live path runs on `mgmt-control-01` with secrets from Phase through `doku-secrets` (`Makefile:928`).

| Workflow | Intended user | Execution path | Published packages really called | Inputs / dependencies | Security boundary | Failure handling | Docs | Tests | Operational evidence | Rating |
|---|---|---|---|---|---|---|---|---|---|---|
| Disposable Linux VM | operator, later Windmill form | `make disposable-vm-up/down/list` (`Makefile:946-962`) → `scripts/disposable-vm.py` → root `terraform/stacks/disposable-vm` → `configure-disposable-vm.yml` | doku-secrets 0.1.0 (`run`); doku-netbox 0.2.1 CLI as a subprocess (`disposable-vm.py:364`); doku-tofu-modules `headless-vm-disposable?ref=v1.2.0` (`disposable-vm/main.tf:20`); doku.infra 0.1.0 | owner, size small/medium, TTL; four slots `lab-disp-01..04` on pve-lab | `DISPOSABLE_VM_APPROVED=yes`; allowlisted child environments; NetBox lease plus lock | `--keep-on-failure`, teardown checks `vmid_absent`/`volumes_absent` | `docs/guides/disposable-vm.md` | `tests/disposable-vm.py` | TASK-058 runs 3 and 4 (2026-12-05, all seven checks true). TASK-083: two runs refused at the cloud-init gate, fixed, **not re-run** | **partial** (current code unproven live; size medium never run) |
| Proxmox provisioning | lead | per-root `make <root>-plan/apply`; deploy runner `deploy.yml` | doku-tofu-modules only in `ci-runner-pool` (v1.1.0) and `disposable-vm` (v1.2.0); other roots use local code | Proxmox token `/pve-management`, local state per root | approval variables, `LEGACY_ENDPOINT_GUARD`, local state on the workstation only | plan before apply; `mgmt-plan` refuses without state | handoff, root READMEs | static validate, per-root offline tests | many task records (TASK-014..046). `deploy` workflow: 6 runs, the last on 2026-11-17 (pack `actions_tasks`) | **lead** |
| Installation media | lead | `make pve-media-*`, `media-audit`, `home-assistant-image`, `pbs-iso` | none | TrueNAS NFS export, root SSH | per-file go from the operator before deletion | audit only reports | `docs/guides/proxmox-installation-media.md` | `tests/pve-media.py`, `media-audit.py` | TASK-067 2026-12-05: audit (23 to copy, 4 duplicated), HAOS image placed, disposable VM from shared media; consolidation step 18 open | **partial** |
| NetBox reconciliation | unattended | `netbox-autosync.timer` → `scripts/secrets.py run … make netbox-autosync` (pack `systemd-user-units.txt:61-64`) → `scripts/netbox-sync.py` | doku-netbox 0.2.1 imported (`netbox-sync.py:51-57`) | Proxmox read token, NetBox token, root SSH for hardware facts | never deletes; `netbox-prune` separate | **No alert for two days.** Every run failed from 2026-12-05 until `707d331221` (2026-12-07, ci-runner-pool), then failed on description length (`cd26d11192`, `ff602f6375`). The staleness metric only arrived in `c4edd510f2` | handoff "NetBox follows the cluster" | `tests/netbox.py`, `netbox-equivalence.py` | TASK-053 live adoption; timer running at pack time | **E2E** (unattended), with a failure-visibility gap now closed |
| IPAM allocation | operator | disposable: `doku-netbox lease`; other guests: Windmill `f/netbox/next_free` (proposal) plus hand-written tfvars; allocation check in `netbox-plan` | doku-netbox for leases only; `next_free.py` has its own NetBox queries (`windmill/f/netbox/next_free.py:32-39`) | NetBox roles and ranges | the proposal reserves nothing | none for the non-disposable path | `windmill/README.md` | doku-netbox SDK tests, `tests/windmill.py` | TASK-025 (2026-11-18) `next_free` run; TASK-058 leases | **partial** |
| Phase credential resolution | every target | `DOKU_SECRETS` (`Makefile:928`) = `.venv/bin/doku-secrets run /path -- cmd`; the autosync unit still goes through `scripts/secrets.py run` | doku-secrets 0.1.0 (pinned by hash, `requirements-doku.txt:10`) | an interactive Phase session (operator) | values only in the child's environment | — | handoff | `tests/secrets.py` | TASK-050/051 completed; used by every live run since 2026-12-04 | **E2E** on the workstation |
| Ansible configuration | lead | `make <x>-configure` → `$(COLLECTIONS_STEP)` (`Makefile:115-139`) → playbooks | doku.infra 0.1.0 in 10 playbooks (`grep doku.infra ansible/playbooks`) | inventories from OpenTofu outputs or NetBox | approval variables; checksum-pinned collection | `--check --diff` where meaningful | handoff | `tests/collection-adoption.py`, syntax checks | TASK-060: storage-01 check run; many configure runs | **lead** |
| Monitoring enrollment | lead | `make observability-agents` (`Makefile:1622`), `observability-hosts` | none | OpenTofu or NetBox inventory | approval variable | — | handoff only, **no guide** | `tests/observability.py` | TASK-058 `metrics_node_load1` check; TASK-068 Garage scrape | **lead** |
| Kubernetes application | lead | commit under `services/<svc>` → Argo CD app (`services/argocd/apps/*.yaml`, 12 apps); `make <svc>-secrets/deploy` for the secrets | none | Secrets written from Phase | ADR-011; no `helm` by hand | Argo CD sync status | service catalog, per-service guides for some | per-service tests | many deployments (Windmill, NetBox, Wiki.js, Plane, Renovate) | **E2E** for changes, **lead** for secrets |
| Database integration | lead | add a name to `ansible/vars/postgresql-apps.yml`, `PG_APP_<NAME>_PASSWORD` in `/postgresql`, `make postgresql-configure` (`Makefile:1496`) | doku.infra | superuser password | approval variable; `sslmode=require` | — | handoff (M007 bullet) | `tests/postgresql.py`, `tests/data-services.py` | Plane, OpenProject, NetBox, Authentik databases exist | **lead** |
| Garage buckets | lead | `make garage-buckets-plan/apply` (`Makefile:2036`) → `scripts/garage-buckets.py` | none | `/garage` admin key | plan before apply, one key per consumer | — | `docs/guides/garage.md` | `tests/garage.py` | TASK-068 completed (2026-12-05 live); all 5 acceptance boxes unchecked | **lead** |
| Backup and restore | operator | PBS: `make pbs-*`, `pbs-restore-test` (`Makefile:2262`); PostgreSQL: branch `worker/task-070-backups` only | none | PBS VM on TrueNAS (not installed); recovery bundle copy outside the homelab (operator) | gated targets | alerts designed | `docs/guides/proxmox-backup-server-on-truenas-…md`; `docs/guides/postgresql-backups.md` **does not exist on main** | `tests/pbs.py` | **None recorded.** TASK-066 steps 3–9 open; TASK-070 in review; TASK-004 blocked; handoff: "No database backups yet", Home Assistant "No backup exists yet" | **paper** |
| Windmill interfaces | operator | `make windmill-push` (`Makefile:3133`) → `scripts/windmill-admin.py` | none | `/windmill` token | the scripts propose, they never provision (`windmill/README.md`) | schedules with retries | `windmill/README.md`, `docs/guides/wiki.md` | `tests/windmill.py`, `windmill-k3s.py` | TASK-025 (3 scripts run, 2026-11-18); wiki freshness schedule enabled 2026-12-05 | **partial** (see §4) |
| Package publication | lead | tag `v*` → `release.yml` on label `doku-ci` (pack `repos/doku-automation/*/.forgejo/workflows/release.yml:8-15`); consumers pin by hash (`requirements-doku.txt`) and by checksum (`ansible/requirements.yml`) | — | the publication runner, off by default (handoff, Runners row) | protected tags, hash pins | — | **no publication guide in homelab-iac** (only `docs/guides/plane.md` names `doku-pin.py`) | SDK CI | 5 PyPI versions in the registry, all from 2026-12-04 (pack `packages_doku-automation.json`); none since | **lead** |

Performance: the only measured workflow is the disposable VM (`tofu apply` 15 min 7 s before TASK-083, 39 s after;
full end-to-end time "not measured yet", TASK-083 evidence). No other workflow records a duration.

## 4. Windmill

| Path | What it does | Calls a versioned workflow? | Deployed per the repository |
|---|---|---|---|
| `f/netbox/inventory_summary`, `list_roles`, `next_free` | read-only NetBox queries (44–54 lines each) | no: its own queries, not the doku-netbox allocation check | yes, 2026-11-18 (TASK-025 evidence) |
| `f/plane/reconcile` (+ `reconcile_every_15min`) | downloads main's archive, installs pinned doku-plane, runs `plane-sync.py reconcile` | yes (main's `scripts/plane-sync.py`) | schedule committed `enabled: false` (`windmill/f/plane/reconcile_every_15min.schedule.yaml:8`); never enabled per the TASK-056 record |
| `f/wiki/freshness` (+ schedule) | downloads `scripts/wiki-export.py` from main and runs `--freshness`; pushes a metric | yes, but **unpinned**: whatever main holds when it runs | enabled 2026-12-05 (schedule comment) |

No operator form exists that performs an action. The one planned form, TASK-084 (Windmill form for the disposable VM),
is an empty record: Goal blank, one empty acceptance box (`tasks/TASK-084-…md:50-62`). The README still describes the
Plane key and schedule as current. An operator who opens Windmill today finds three read-only NetBox queries and a
monitoring check.

## 5. Project management and orchestration

### 5.1 Task records as work packages (offline plan, 112 records)

`openproject-migrate.py plan --prefix scratch- --no-plane-export` ran without a credential. It mapped the records to
8 projects (99 to homelab-iac) and 110 `blocked` relations with 0 problems. Statuses: Backlog 22, Ready 11,
Implementation 9, Review 9, Waiting for CI 1, Integration / Operational Verification 20, Blocked 4, Done 34,
Cancelled 2, **Superseded 0**. My own checks on `tasks/*.md` follow (script kept in the job's scratch area,
not in Git):

| Check | Result |
|---|---|
| Self-contained (goal and acceptance text; completed with evidence) | 108 of 112. Goal empty: TASK-084, TASK-085. Acceptance empty: TASK-083, TASK-084, TASK-085, TASK-086 |
| Completed with evidence | 34 of 34. 30 have it only in the body table, none in the `evidence` field |
| Completed with unchecked acceptance boxes | TASK-050 (7 of 7), TASK-068 (5 of 5), TASK-085 (1 of 1, empty), TASK-025 (2 of 6), TASK-013 and TASK-026 (1 each) |
| **Evidence stored one character per list item** | TASK-062, 064, 066, 070, 071, 091, 092, 093, 094, 096, 098, 099 (136 to 929 items each; e.g. `tasks/TASK-096-…md:29-30`). `plane_content.render` writes one bullet per item (`scripts/plane_content.py:401-403`). All were added by the same kind of edit on 2026-12-05 (first: `45a7a0c1d0`) |
| Dependencies on cancelled work | open TASK-053, TASK-059, TASK-061 → TASK-052 (cancelled, "superseded by TASK-061": TASK-061 depends on the record it superseded); TASK-005 → TASK-002 |
| Completed records depending on unfinished ones | 13 relations, e.g. TASK-058 (completed) → TASK-057, TASK-061 (in progress), TASK-052 (cancelled) (`tasks/TASK-058-…md:13-17`); TASK-009 → TASK-011 (planned) |
| Superseded work marked | **none**: no record has `superseded_by`. TASK-052 and TASK-089 state supersession only in prose. The Plane-only records (TASK-055, 056, 063, 071, 087, 089) are still `in-progress`/`planned` although M025 stopped them |
| Status vs evidence | TASK-107 `planned` while this audit runs. TASK-092 at stage `ci` and TASK-094/095 at `review`, though their code is on main. TASK-053 `in-progress` after live adoption. M019 active although TASK-058 is completed |
| `program` blocks vs Git | blockers that are no longer true: TASK-061 waits for "the first uninterrupted live disposable-VM run", which ran unattended on 2026-12-05 (TASK-058 run 4). TASK-048 says claude-worker has no Claude Code login, yet worker sessions run. Branches named in blocks (e.g. `wt/task-092-openproject`, `worktree-task-070-backups`) exist only in the lead's checkout; Forgejo has `main` and `wiki` (pack `branches_limit_50.json`). TASK-101 and TASK-103 name sessions but no branch. `program-board --check`: 83 blocks, 0 errors (it does not check these) |
| Priorities | 11 critical, 54 high, 43 medium, 4 low: 58 % high or above; TASK-001 maps to "Immediate" |
| Assignments | the manifest carries no assignee. `program.agent` is free text and is not mapped, so every work package arrives unassigned |

### 5.2 Orchestration as built

- **Finding ready work.** `make program-board` (`scripts/program-board.py`, read-only over `tasks/`) is what
  the repository can actually run. The guide still names Plane as "the operational interface" and `make plane-board`
  as the starting point (`docs/guides/engineering-orchestration.md:104`, `:559-562`).
- **Giving work to a worker.** `scripts/agent-worker.sh prepare|start|send|fetch`: a clone without an origin,
  results fetched by bundle, a brief file. `start --task` sends `assign` to Plane through `plane-task.py`
  (`agent-worker.sh:196`), and a Plane failure is only a warning.
- **Worker reports.** The Plane relay was designed for this: an outbox in `/srv/plane-relay/spool/<slug>`, the
  `plane-broker.timer` every 2 minutes, and a mirror. The record shows it never ran. All 32 spool directories were
  created at the same instant (2026-12-05 00:11:56) and each holds only an empty `inbox.jsonl`. No outbox exists
  anywhere, and `mirror/` is empty. `plane-broker.timer` is installed but absent from `list-timers` (pack
  `systemd-user-units.txt:1-8, 67-70`). Clones prepared since 2026-12-05 15:25 (task-091 … task-103, the audit clones)
  have no `.plane/slug` and no spool, although `prepare` creates both (`agent-worker.sh:163-166`). Workers in practice
  report through the brief's final message and a report under `.local/reviews/` (TASK-070 evidence).
- **OpenProject (TASK-096).** The design is one `dokulab-worker` identity for all workers, with a role that cannot edit,
  delete or move work packages (`services/openproject/structure.yaml:159-183, 238-246`), and a fallback to the relay
  with an adapter. Nothing of it is verified, and the task is `planned` with no evidence beyond the corrupted list.

| Directive section 40 item | State |
|---|---|
| Program Management coordinates; persistent project per repository | designed (`structure.yaml`, 8 projects); not applied live (TASK-094 review); `renovate-config` has no project by decision |
| Self-contained work packages, meaningful acceptance criteria | 108/112 by text; 12 with unreadable evidence (A4-01); 6 completed with unchecked criteria |
| Accurate dependencies | 110 relations kept as is, including 4 into cancelled work and 13 completed-on-unfinished |
| Assignments reflect worker execution | missing: no assignee mapping, one shared worker identity |
| Priorities | mapped 1:1; inflated (58 % high or above) |
| Implementation, review, CI and integration distinguishable | designed (statuses exist); stages in Git partly stale |
| Completion evidence; superseded work identified | evidence present; Superseded status exists but 0 records reach it |
| Wiki.js, Forgejo, CI and release links | Forgejo source link per record; Wiki.js "where one exists"; no CI or release link field |
| Lead discovers ready work through OpenProject | missing (TASK-096/097 planned) |
| Workers retrieve, register, report through MCP or a restricted interface | missing; the Plane relay was never used |
| No administrator credential to workers | designed (worker role, forbidden list tested offline) |
| Retire Plane only after the transition | respected so far: nothing retired |

## 6. Obsolete integration inventory

### 6.1 Plane (replaced by OpenProject, ADR-027). Removal only after TASK-097's verified cutover and TASK-098

| Component | Where | Replacement | Removal condition / note |
|---|---|---|---|
| Deployed app | `services/argocd/apps/plane.yaml`, `services/plane/*` (chart plane-ce 1.9.2, patches, redirects) | OpenProject app | TASK-098: scale to zero or read-only first; keep it restorable for the rollback period |
| Attachment mirror and alerts | `services/plane/mirror/*` (CronJob `suspend: true`, `cronjob.yaml:21`); `services/observability/alerts.yml:233-257` (4 `PlaneObjectsMirror*` rules) | none: TASK-071's switch was reverted (`4e777224a7`) | already dead code; remove with TASK-098 |
| Garage buckets and keys | `services/garage/buckets.yaml:27-35, 47-53` (`plane-uploads*`) | `openproject-attachments` | live existence unknown (question L4) |
| Data | DB `plane` (`ansible/vars/postgresql-apps.yml:20`); `services/data-services-exceptions.yaml:12-31` | DB `openproject` | the database is deleted only with the operator's approval (TASK-098) |
| Names and cards | DNS `ansible/vars/dns.yml:45`; Homepage `services/homepage/config/services.yaml:60` ("Legacy"); `services/homepage/metrics/sources.json:33` | OpenProject card (after acceptance) | at cutover |
| Workstation units | `plane-broker.service`/`.timer` (pack units file lines 38-40, 67-70; repository copy `services/plane/broker/`); `/srv/plane-relay` with an `agent_worker` role default (`ansible/roles/agent_worker/defaults/main.yml:11-12`) | the TASK-096 path | the timer is already inactive; uninstall after cutover |
| Windmill | `windmill/f/plane/*` (schedule disabled), workspace variable `f/plane/api_key` | — | remove the script and variable; revoke the key (TASK-098) |
| Make targets | 33 targets `plane-*` (`grep -o '^plane[a-z-]*:' Makefile`), comment block `Makefile:964-973` | `openproject-*` targets | after cutover; `plane-export` is needed for the final export |
| Scripts | 14 `scripts/plane*.py` (7,240 lines) | `openproject_*.py` | **`plane_content.py` and `plane_description.py` are imported by `openproject-migrate.py:63-64`.** They must be renamed or kept, not deleted |
| Tests and CI | `tests/plane*.py` (8), `tests/requirements-plane-contract.txt`, `tests/fixtures/fake-doku-plane/`; Validate steps `.forgejo/workflows/validate.yml:343-395` (5 Plane steps, including a network contract test the merge gate skips, `scripts/merge-gate-steps.py:100`) | OpenProject tests | with the scripts |
| Package | `doku-plane==0.3.0` pinned (`requirements-doku.txt:16`), installed in the workstation `.venv` (pack `python-and-collections.txt`); repository `doku-plane-sdk`; Renovate entry `services/renovate/config.js:19` | none (TASK-096 decides on a `doku-openproject`) | mark the repository deprecated; keep the releases |
| Documents | `docs/guides/plane.md`, ADR-022 (accepted, Plane owns the work state), `docs/reference/external/plane-1-5-1-…`, orchestration guide §"Plane", `windmill/README.md`, M017 | ADR-027, `docs/guides/openproject*.md` | ADR-022 superseded by TASK-097; guides corrected now (they describe a path that is not used) |
| Credentials | Phase `/plane` (`PLANE_API_KEY`, the automation identity `dokulab-automation`) | `/openproject*` | revoke after cutover (TASK-098) |

### 6.2 Other integrations for things that no longer exist (named only; nothing destructive recommended)

| Item | Evidence | Note |
|---|---|---|
| Infisical (Phase active since 2026-11-18) | `collections/requirements.yml:11` (`infisical.vault`), `requirements-controller.txt:2` (`infisicalsdk==1.0.16`), `services/ci-images/base/Dockerfile:9-22` (installs the Infisical CLI), `ansible/playbooks/deploy-monitoring.yml:11-29` and `configure-windmill.yml:25-34` (`Makefile:490` prompts for an Infisical client secret), `.infisical.json` tracked; handoff still says "Infisical today" and `infisical login` | the playbooks target deleted guests (monitoring VM 208, Windmill CT210) |
| Flux / Stage A | `make flux-check/flux-install`, `ansible/playbooks/bootstrap-flux.yml`, `gitops/stage-a/`, `STAGE_A_DIR := terraform/stacks/pve-lab-k3s` (`Makefile:193`); `flux-demo`, `stage-a`, `stage-a-inputs`, `k3s-bootstrap` in the recorded offline tests | Stage A VMs deleted 2026-11-21 (handoff); Argo CD is the GitOps tool (ADR-011) |
| Forgejo built-in wiki | `harness-wiki-publish.yml` (215 successful `publish` runs, the last on 2026-12-07), `scripts/forgejo-wiki.py`, `make forgejo-wiki`; repository `has_wiki: true`, `external_wiki: null`, 200 pages (pack) | Wiki.js is the portal (TASK-088, TASK-111); keep publishing until Forgejo's external wiki points at Wiki.js |
| Legacy roots of deleted guests | `deb13-monitoring`, `pve-lab-k3s`, `pve-core-windmill`, `pve-core-tfstate` (`tfstate-*` targets, `tests/tfstate-backups.py`), `pve-core-garage`, `pve-tailscale-routers`, `pve-lab-controller`, `pve-lab-workstations`, `pve-compute-forgejo-runner*` | never re-init or move (AGENTS.md); TASK-075 is planned for the data-server ones |
| CT301 runner | stopped and disabled (handoff) | operator's decision |

## 7. Human-facing acceptance (section 41), as the repository shows it

| Service | Homepage card | Name/route (`ansible/vars/dns.yml`) | Sign-on (`AUTHENTIK_CLIENTS`/`FORWARD_AUTH`, `Makefile:3146-3148`) | Guide |
|---|---|---|---|---|
| OpenProject | yes, "being deployed" | yes (`:46`) | its own (OIDC only if CE allows, TASK-092) | `openproject*.md` (3) |
| Plane | yes, "Legacy" | yes | its own | `plane.md` |
| Windmill, NetBox, Wiki.js, Argo CD, Headlamp, Grafana | yes | yes | Authentik OIDC | wiki.md only; others in the handoff |
| Homepage, Hubble, media (*arr) | yes | yes | forward auth | media-stack.md |
| PBS | yes, "being installed" | yes | Authentik (`PBS`) | PBS guide |
| Garage | yes, opens the guide (API only) | `s3` | — | garage.md |
| Phase, Vaultwarden, Forgejo, Nextcloud, Jellyfin, Seerr, Home Assistant, TrueNAS | yes | yes | their own | Home Assistant, media; others none |
| Renovate | yes (links to the bot's Forgejo user) | — | — | `services/renovate/README.md` |

Stale card text: "PVE Core: k3s · storage · PostgreSQL · runner" and "PVE Infra: DNS · PostgreSQL"
(`services/homepage/config/services.yaml`) contradict the handoff (storage-01 and the runners are on pve-compute,
DNS moved to pve-core, pve-infra holds the edge and the media containers).

**Operator-only steps recorded as open** (from `program.blockers`):

| Task | Step |
|---|---|
| TASK-019, TASK-066, TASK-070 | copy of the recovery bundle, the age identity and the Phase recovery kit outside the homelab (gates backup jobs and key recovery) |
| TASK-066 | PBS install: VM display (step 6), passphrase on paper (step 8) |
| TASK-070 | approval to restart the shared PostgreSQL (backup guide step 9) |
| TASK-055 | go for root SSH to the database hosts (Plane database restore test) |
| TASK-067 | a go per file before a node-local copy of installation media is removed |
| TASK-078 | egress filter decision, the node for ci-runner-02, the trusted label |
| TASK-043 | another network adapter for pve-management |
| TASK-037 | bond0 to its SFP+ member from the NAS console |
| TASK-030 | rack positions, Wi-Fi names, what sits behind switch port 3 |
| TASK-035, TASK-039 | look at the Forgejo wiki and Wiki.js pages, and at each restyled interface, in a browser |
| TASK-036 | Prowlarr indexer accounts; playback on a real device |
| TASK-040 | Home Assistant API token at `/home-assistant`; the owner's guide steps |
| TASK-044 | confirm a Vaultwarden sign-in from a device |
| TASK-049 | create the routine `doku-code` token so the superadmin token can be revoked |
| TASK-054 | decide on a read-only github.com token for Renovate |
| TASK-088 | Wiki.js read access (administrators only unless opened) |
| TASK-091, TASK-087 | may overrule the lead's choices (ADR-026; assignment by trusted comment) |
| TASK-048 (stale) | claude-worker's `/login` (sessions already run) |

## 8. Findings

| ID | Severity | Class | Finding | Evidence | Remediation |
|---|---|---|---|---|---|
| A4-01 | high | verified | 12 task records hold `evidence` as one list item per character (136–929 items). The migration renders each as a bullet, and `harness check` and the plan do not detect it | `tasks/TASK-096-…md:29-30`; `scripts/plane_content.py:401-403`; first in `45a7a0c1d0` | rejoin the strings in those 12 records before the real plan; add a plan or harness check that refuses one-character evidence items |
| A4-02 | high | verified | Backup and restore has no operational evidence: no PBS, no database backup on main (`postgresql-backups.md` only on `worker/task-070-backups`), no restore shown for any service | TASK-066, TASK-070, TASK-004 blockers; handoff "No database backups yet" | finish TASK-070's merge and TASK-066 steps 3–9 behind the operator's recovery-bundle copy; record a first restore |
| A4-03 | high | verified | Directive section 40 is not implemented. Scheduling and worker reporting through OpenProject (TASK-096, TASK-097) are `planned`, and the Plane path never carried a message: 32 empty spools, no outbox, empty mirror, timer inactive, Windmill schedule disabled | `/srv/plane-relay/spool/*`; pack units file; `reconcile_every_15min.schedule.yaml:8` | build TASK-096 against what is used today (brief plus report plus fetch); do not port the unused relay by default |
| A4-04 | high | verified | The disposable-VM workflow is unproven on current code. Both runs after module v1.2.0 were refused at the cloud-init gate, and the fix was never run live. TASK-058 stays `completed` and depends on two unfinished records | TASK-083 evidence (2026-12-05); `tasks/TASK-058-…md:13-17` | one measured live up/down from current main; record the end-to-end time |
| A4-05 | medium | verified | The NetBox autosync failed on every run for about two days without an alert. The staleness metric came only with the fix, and description-length failures followed | `707d331221`, `c4edd510f2`, `cd26d11192`, `ff602f6375` | keep the new `AutomationJobStale`; add the same success metric to every unattended timer |
| A4-06 | medium | verified | Superseded work is not identified: no `superseded_by` anywhere, so 0 work packages become Superseded. Plane-only records stay open, and 4 open records depend on cancelled TASK-052/TASK-002 | §5.1 | set `superseded_by` (TASK-052, TASK-089, the Plane-only records per TASK-098) and repair the dependencies before the real plan |
| A4-07 | medium | verified | Statuses and program blocks contradict Git and evidence: completed records with all criteria unchecked (TASK-050, TASK-068, TASK-085), 13 completed→unfinished dependencies, stale stages and blockers (TASK-092, 094, 095, 061, 048, 107) | §5.1 | one lead pass over these records; have `program-board --check` flag completed→unfinished dependencies and unchecked criteria |
| A4-08 | medium | verified | The orchestration guide, `windmill/README.md` and ADR-022 describe Plane as the live interface and owner of work state, but nothing writes to Plane since 2026-12-05 | `engineering-orchestration.md:104,559-562`; ADR-022 | mark the Plane path suspended in the guide now; supersede ADR-022 at TASK-097 |
| A4-09 | medium | verified | Assignments will not survive the migration: no assignee mapping, `program.agent` is free text, one shared worker identity | manifest fields; `structure.yaml:238-246` | map lead and worker to OpenProject users at migration; keep the session in a custom field |
| A4-10 | medium | verified | No Windmill form performs any operation; the planned one (TASK-084) is an empty record. `f/wiki/freshness` and `f/plane/reconcile` execute code downloaded from main without a pin | `windmill/f/*`; `tasks/TASK-084-…md:50-62` | write TASK-084's goal and criteria; pin the downloaded script to a commit or ship it with the script |
| A4-11 | medium | recommendation | `plane_content.py`/`plane_description.py` are dependencies of the OpenProject migration; a mechanical Plane cleanup would break it | `openproject-migrate.py:63-64` | rename them as the OpenProject renderer before TASK-098 |
| A4-12 | low | verified | Infisical, Flux/Stage A and the tfstate container remain as collections, packages, CI image tooling, playbooks, targets and offline tests | §6.2 | retire with TASK-075 or a follow-up; drop retired-root tests from the verification set only when their roots are archived |
| A4-13 | low | verified | No operator guide for package publication, monitoring enrollment, Ansible configuration or most core services (Windmill, NetBox, Argo CD, Authentik, Phase): the 300-line handoff is the only source | `docs/guides/` listing | short guides per workflow, starting with backup/restore and publication |
| A4-14 | low | verified | Cosmetic: Homepage descriptions of PVE Core and PVE Infra are stale; 58 % of records are high or critical; M019 is still active; TASK-107 is `planned` during its own audit | §5.1, §7 | correct in the next records pass |

## 9. For the lead to verify live

1. **L1 Plane.** What is the last write to Plane, and how far has it drifted from `tasks/`? TASK-095's real plan needs
   a clean plane-sync dry run, and 47 items were never moved to the repository projects (TASK-056).
2. **L2 Broker.** Is `plane-broker.timer` disabled on purpose? `systemctl --user is-enabled plane-broker.timer`.
3. **L3 Clones.** Are the worker clones since 2026-12-05 15:25 prepared by a different `agent-worker.sh` than the
   one on main? They have no `.plane/slug` and no spool.
4. **L4 Garage.** Do the Garage buckets `plane-uploads*` and their keys exist? `make garage-buckets-plan`.
5. **L5 Windmill.** Which scripts and schedules are deployed (`f/plane/reconcile` present? its schedule off?), and does
   the workspace still hold `f/plane/api_key`?
6. **L6 NetBox.** Is the autosync green since `ff602f6375`? `journalctl --user -u netbox-autosync --since today`,
   and is `homelab_job_last_success_timestamp_seconds{job="netbox-autosync"}` present?
7. **L7 OpenProject.** Is it deployed and synced, and has the structure been applied? Argo CD app `openproject`;
   `make openproject-structure-plan`.
8. **L8 Backups.** Does any Proxmox backup job or PostgreSQL backup run anywhere today? `pvesh get /cluster/backup`.

## 10. What works and should be kept

- The disposable-VM orchestrator's shape: one CLI, leases, an allowlisted child environment, teardown checks and
  keep-on-failure. It is the template for the other workflows.
- The NetBox autosync on the published doku-netbox package: the one unattended workflow, now with a staleness alert.
- Hash-pinned package consumption (`requirements-doku.txt`) and the checksum-verified collection step.
- The offline OpenProject migration plan: deterministic, credential-free, explicit about every relation. Run it in CI
  as a records lint once A4-01 is fixed.
- `agent-worker.sh`'s isolation: a clone without an origin, bundle fetch, separate account. It works without Plane.
