---
title: 'Tooling inventory of scripts: repetition and extraction candidates (2026-12)'
description: 'Every file in scripts/ with its callers, tests and verdict; the mechanisms written several times, measured; the smallest extraction per group, OpenProject tooling first (work package #360).'
published: true
tags:
- investigation
- current
- tooling
- scripts
- openproject
- refactoring
editor: markdown
date: '2026-12-09T00:00:00.000Z'
dateCreated: '2026-12-09T00:00:00.000Z'
---

# Tooling inventory of scripts: repetition and extraction candidates (2026-12)

> **ID:** INV-tooling-inventory-of-scripts-repetition-and-extraction-candi · **Type:** investigation · **Status:** current · **Updated:** 2026-12-09 · **Source:** Homelab/homelab-iac · commit [63eae5c0adb4](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/63eae5c0adb4b0e6c49154cc13c9c1cdc9212c9a/docs/investigations/tooling-inventory-of-scripts-repetition-and-extraction-candi.md) · `docs/investigations/tooling-inventory-of-scripts-repetition-and-extraction-candi.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/tooling-inventory-of-scripts-repetition-and-extraction-candi.md)
>
> **Related:** [Engineering audit 2026-12, part 1: repository architecture, SDK adoption and duplicate implementations](/docs/investigations/engineering-audit-2026-12-part-1-repository-architecture-sdk) · [DokuLab engineering program](/docs/architecture/dokulab-program) · [OpenProject structure as code](/docs/guides/openproject-structure)

## Question

Where does the repository's own tooling (`scripts/`) repeat itself or re-implement something generic, and what is the
smallest extraction that would make it leaner? The OpenProject tooling comes first (work package #360, parent #349).
This is analysis only: nothing is moved or deleted here, and each move below becomes its own work package.

## Method

- Tree at `bec92b7f` (main, 2026-12-09). 84 files, 31,164 lines (`wc -l`); 14 OpenProject files, 7,891 lines.
- **Called by**: `git grep` for the file name, and for a module also for its imports, over the whole tree. "Make" is a
  call from `Makefile` or a `*.mk`, "CI" a workflow step. "named in" means the file name appears there: usually a
  call or an import, sometimes only a comment. Documentation, task and history records are not counted as callers.
- **Tests**: the files under `tests/` that name the script (fixtures left out).
- **Repetition**: function spans measured with Python's `ast` (start and end line of each `def` or `class`), and
  shell functions compared with `diff`. "Lines removed" counts the copies' lines minus what each call site keeps;
  "lines added" is an estimate of the shared helper's size. Both are estimates until the move is made.
- **Siblings** only through this repository's documents: the [program registry](/docs/architecture/dokulab-program)
  and [audit part 1](/docs/investigations/engineering-audit-2026-12-part-1-repository-architecture-sdk) (section 6, duplicate
  implementations D1 to D11).
- **Not read**: `scripts/secrets.py` and `scripts/ensure-secrets.py`. The session's permission layer refused the
  commands that read them. Their callers are listed. What the wrapper implements itself is audit part 1's D7 and
  A1-07 and is not repeated here.

## Verdicts

- **specific**: this repository's infrastructure or this program's policy; no other repository would run it.
- **specific (legacy root, guarded)**: the only callers are Make targets for a legacy root (`pve-lab-k3s`,
  `pve-tailscale-routers`, `pve-core-windmill`), behind `LEGACY_ENDPOINT_GUARD`; `windmill-configure.sh`'s targets have
  an approval variable instead. These 5 files, 449 lines,
  are not dead by this inventory's rule. They go when their roots are retired, which is the legacy decision's to
  make, not this inventory's.
- **generic**: another repository would need it. The note says whether a second consumer exists. Today none does.
- **duplicates a package**: the same job as a DokuLab package.
- **dead**: no caller except its own test.

Totals: 76 specific (5 of them legacy), 5 generic (4 of them OpenProject), 2 duplicate a package, 1 dead.

## Findings

Verified by the commands in Method, at `bec92b7f`.

### Table

| Script | Lines | What it does | Called by | Tests | Verdict | Note |
|---|---:|---|---|---|---|---|
| `access-probes.py` | 217 | writes the access probes into the Alloy configuration from `ansible/vars/dns.yml` | named in Ansible; named in `grafana-dashboards.py` | access.py, workstation-agent.py | specific |  |
| `agent-worker.sh` | 428 | starts and drives delegated worker sessions as `claude-worker` | Make; named in Ansible; named in `lead-cleanup.sh`, `openproject_dispatch.py` | agent-worker.py, lead-cleanup.py, merge-gate.py +1 | specific | program orchestration of this repository's lead |
| `authentik-admin.py` | 110 | Authentik administration from the workstation | Make | authentik.py | specific | own JSON client (H1) |
| `check-quality.py` | 302 | offline parsing and workflow guards (CI) | CI validate.yml; named in `merge-gate-steps.py` | tempdirs.py | specific | doku-engineering's convention checks may overlap; not comparable from here |
| `ci-base-digest.sh` | 50 | reads a `ci-base` digest from the registry | Make; CI publish-ci-base.yml | ci-runner.py | specific |  |
| `ci-collector.py` | 653 | Forgejo Actions metrics to VictoriaMetrics | Make; CI validate.yml; named in `grafana-dashboards.py` | ci-collector.py, observability.py | specific | own client and redirect guard (H1, H2), state write (L1) |
| `ci-runner-pool-preflight.py` | 189 | memory preflight of a pool runner's node | Make; named in `proxmox_read.py` | ci-runner.py, validation-guest.py | specific | uses `proxmox_read` |
| `disposable-vm.py` | 813 | disposable VM lifecycle on pve-lab | Make; CI validate.yml; named in Ansible; named in `job_metrics.py`, `netbox-sync.py`, `pbs-alert-check.py`, `proxmox_read.py` | collection-adoption.py, disposable-vm.py, pbs.py +1 | specific | uses doku-netbox, `proxmox_read`, `job_metrics`; own lock (L1) |
| `docs-maps.py` | 502 | generated tables of `docs/home.md`, `docs/hubs/` | Make; CI harness-wiki-publish.yml; named in Windmill; named in `lead-integrate.sh`, `merge-gate-steps.py`, `renovate-coverage.py`, `wiki-export.py` | access.py, merge-gate.py, renovate-coverage.py +1 | specific |  |
| `edge-status.py` | 60 | read-only state of the edge proxy pair | Make | — | specific |  |
| `ensure-secrets.py` | 67 | generates a service's missing secrets | Make | authentik.py, openproject.py, truenas-vms.py | specific | not read: see Method |
| `forgejo-external-wiki.py` | 256 | sets each repository's Wiki tab through Forgejo's API | Make; CI harness-wiki-publish.yml, validate.yml; named in `merge-gate-steps.py` | forgejo-external-wiki.py | specific | own client and redirect guard (H1, H2) |
| `garage-buckets.py` | 352 | Garage layout, buckets, keys via admin API | Make; named in `openproject-admin.py` | garage.py, openproject.py | specific | own client (H1) |
| `garage-selftest.py` | 250 | S3 self-test of Garage (own SigV4 signer) | Make | garage.py | specific | the signer's second consumer (`plane-objects.py`) is gone with Plane (audit D9 is stale) |
| `grafana-dashboards.py` | 664 | generates the per-platform Grafana dashboards | — | log-redaction.py, observability.py, versions.py | specific | run by hand; `--check` from tests |
| `haos-image.sh` | 56 | puts the HAOS image on installation storage | Make | home-assistant.py, pve-media.py | specific |  |
| `haos-network.sh` | 52 | fixed address of the HAOS VM | Make | home-assistant.py | specific |  |
| `home-assistant-config.py` | 119 | Home Assistant packages from Git | Make | home-assistant.py | specific | own client (H1) |
| `homepage-jellyfin-key.py` | 49 | Jellyfin API key for Homepage | Make | — | specific | own client (H1) |
| `host-facts.py` | 186 | hardware facts of the host as JSON | Make; named in `netbox-sync.py` | netbox.py | specific | feeds netbox-sync |
| `install-hooks.sh` | 27 | installs the pre-push hook | Make; named in `lead-integrate.sh` | merge-gate.py | specific |  |
| `job-success-metric.py` | 36 | pushes one timer success through `job_metrics` | Make; named in `job_metrics.py` | netbox.py, observability.py, os-patching.py +1 | specific |  |
| `job_metrics.py` | 36 | the one VictoriaMetrics job-metric push (audit A1-05) | Make; named in `ci-collector.py`, `disposable-vm.py`, `job-success-metric.py`, `lead-integrate.sh` +3 | merge-gate.py, shared-clients.py | specific | shared module, 7 importers |
| `k3s-lab.py` | 124 | Stage A inventory and token for `pve-lab-k3s` | Make | k3s-bootstrap.py | specific (legacy root, guarded) | Make targets behind `LEGACY_ENDPOINT_GUARD` |
| `lead-cleanup.sh` | 510 | removes the lead's finished by-products | Make | lead-cleanup.py | specific | `neutralize` copied from lead-integrate (X1) |
| `lead-integrate.sh` | 1504 | integrates a worker branch through the merge gate | Make; named in Ansible; named in `job_metrics.py`, `lead-cleanup.sh`, `merge-gate-remote.sh`, `merge-gate-report.py` +2 | agent-worker.py, lead-cleanup.py, merge-gate.py +1 | specific | `neutralize` (X1) |
| `media-audit.py` | 338 | read-only audit of installation media | Make; named in `proxmox_read.py` | media-audit.py, shared-clients.py | specific | uses `proxmox_read` |
| `media-backup.sh` | 36 | one archive of the media services | Make | media.py | specific |  |
| `media-connect.py` | 401 | connects the media applications' APIs | Make | media.py | specific | own client and redaction (H1, R1) |
| `media-status.sh` | 30 | read-only state of the media containers | Make | media.py | specific |  |
| `merge-gate-remote.sh` | 259 | the validation guest's side of the gate | named in `lead-integrate.sh` | merge-gate.py | specific |  |
| `merge-gate-report.py` | 693 | the merge gate's run report | named in `grafana-dashboards.py`, `job_metrics.py`, `lead-integrate.sh`, `merge-gate.sh` | merge-gate.py, observability.py, shared-clients.py | specific | atomic write (L1) |
| `merge-gate-steps.py` | 1387 | CI workflows → the gate's step plan | named in Ansible; named in `docs-maps.py`, `grafana-dashboards.py`, `lead-integrate.sh`, `merge-gate-remote.sh` +1 | merge-gate.py, validation-guest.py | specific |  |
| `merge-gate.sh` | 674 | runs one merge candidate through the whole CI suite | Make; named in Ansible; named in `lead-integrate.sh`, `merge-gate-report.py`, `merge-gate-steps.py` | forgejo-external-wiki.py, merge-gate.py, tempdirs.py | specific |  |
| `mgmt-gpu-switch.sh` | 57 | GPU switch of the management VM, run on the host | Make | — | specific |  |
| `netbox-sync.py` | 1151 | NetBox reconciliation on doku-netbox | Make; CI validate.yml; named in `disposable-vm.py`, `proxmox_read.py` | collection-adoption.py, netbox-equivalence.py, netbox.py +2 | specific | wraps doku-netbox; own `http()` (H1) |
| `openproject-admin.py` | 1404 | administration checklist through the web UI | Make; CI validate.yml; named in `openproject_checklist.py`, `openproject_web.py` | openproject-admin.py | specific | DokuLab policy; own paginator (O1) |
| `openproject-export.py` | 406 | durable export of the work packages | Make; CI validate.yml | openproject-export.py | specific | own paginator, identity check (O1, O2) |
| `openproject-structure.py` | 701 | the structure CLI: plan/apply, cycle, ready, dispatch, checks | Make; CI validate.yml; named in `check-quality.py`, `openproject_api.py`, `openproject_checklist.py`, `openproject_checks.py` +5 | openproject-admin.py, openproject-export.py, openproject-structure.py | specific | DokuLab policy |
| `openproject_api.py` | 374 | API v3 client: HAL, retries, pages, forms, lockVersion | named in `openproject-admin.py`, `openproject-export.py`, `openproject-structure.py`, `openproject_checks.py` +5 | openproject-dispatch.py, openproject-structure.py, openproject-text.py | generic | no second consumer today; see OpenProject |
| `openproject_checklist.py` | 138 | administration checklist from `structure.yaml` | named in `openproject-structure.py` | openproject-structure.py | specific |  |
| `openproject_checks.py` | 708 | permission and transition table run | named in `openproject-structure.py`, `openproject_api.py` | openproject-admin.py, openproject-structure.py | specific | DokuLab roles |
| `openproject_config.py` | 556 | `structure.yaml` model and validation | named in `openproject-admin.py`, `openproject-export.py`, `openproject-structure.py`, `openproject_checklist.py` | openproject-admin.py, openproject-dispatch.py, openproject-structure.py | specific | DokuLab structure |
| `openproject_cycle.py` | 878 | the lead's cycle, ack, assign, release | named in `openproject-structure.py`, `openproject_dispatch.py` | openproject-structure.py | specific | state and lock (L1) |
| `openproject_dispatch.py` | 762 | the deterministic dispatcher | named in `openproject-structure.py` | openproject-dispatch.py | specific | own paginator, state and lock (O1, L1) |
| `openproject_mcp.py` | 304 | minimal client for OpenProject's MCP endpoint | named in `openproject_api.py`, `openproject_checks.py` | openproject-structure.py | generic | no second consumer today |
| `openproject_ready.py` | 316 | ready-work selection from the saved query | named in `openproject-export.py`, `openproject-structure.py`, `openproject_cycle.py`, `openproject_dispatch.py` | openproject-structure.py | specific | own paginator, identity check (O1, O2) |
| `openproject_text.py` | 455 | text neutralisation for OpenProject fields | named in `openproject-structure.py`, `openproject_checks.py`, `openproject_cycle.py`, `openproject_ready.py` +1 | openproject-structure.py, openproject-text.py | generic | no second consumer today |
| `openproject_text_check.py` | 341 | live check of `gfm()` against OpenProject's renderer | named in `openproject-structure.py` | openproject-structure.py | specific | scratch-project policy |
| `openproject_web.py` | 548 | browser-shaped session with the admin UI (18.0.1) | named in `openproject-admin.py` | openproject-admin.py | generic | no second consumer today; version-bound |
| `os-patching.py` | 235 | patching table and report | Make; CI validate.yml; named in Ansible; named in `grafana-dashboards.py` | observability.py, os-patching.py | specific |  |
| `pbs-alert-check.py` | 179 | induced failures for the backup alert path | Make | collection-adoption.py, pbs.py | specific |  |
| `pbs-capacity.py` | 587 | PBS datastore capacity estimate | Make | pbs.py | specific |  |
| `pbs-iso.py` | 153 | PBS unattended ISO | Make; named in Ansible; named in `truenas-vms.py` | pbs.py, truenas-vms.py | specific |  |
| `pbs-keys.py` | 452 | PBS client-side encryption keys | Make; named in `pbs-restore-test.py` | pbs.py | specific |  |
| `pbs-proxmox.py` | 600 | PVE side of PBS from `backup-jobs.yaml` | Make; named in Ansible; named in `openproject-admin.py`, `pbs-capacity.py`, `pbs-keys.py`, `pbs-restore-test.py` +1 | pbs.py, shared-clients.py | specific | atomic write (L1) |
| `pbs-restore-test.py` | 273 | PBS restore test on a disposable VM | Make; named in Ansible | pbs.py | specific |  |
| `pin-guest-hostkey.sh` | 66 | pins a guest's SSH host key over two channels | Make; named in `disposable-vm.py` | disposable-vm.py, k3s-cluster.py | specific |  |
| `proxmox_read.py` | 40 | the one read-only Proxmox client (audit A1-05) | named in `ci-runner-pool-preflight.py`, `disposable-vm.py`, `media-audit.py`, `netbox-sync.py` +2 | collection-adoption.py, disposable-vm.py, media-audit.py +1 | specific | shared module, 6 importers |
| `pve-auth-guard.py` | 57 | runs a command only with a verified Proxmox token | Make; named in Ansible; named in `ci-runner-pool-preflight.py`, `pve-discover.py` | deploy-runner.py, k3s-cluster.py, mgmt-control.py +2 | specific |  |
| `pve-discover.py` | 125 | read-only discovery of pve-management | Make; named in `proxmox_read.py` | mgmt-control.py | specific | uses `proxmox_read` |
| `pve-media-mounts.sh` | 145 | root-only mounts for the media containers | Make; named in `media-connect.py`, `media-status.sh` | media.py | specific |  |
| `pve-media-storage.py` | 76 | prints the one-time `media` storage registration | Make | pve-media.py | specific |  |
| `renovate-coverage.py` | 525 | dependency coverage inventory | Make; CI validate.yml; named in `docs-maps.py` | renovate-coverage.py, versions.py | specific |  |
| `run-preflight.py` | 411 | memory preflight before a heavy k3s run | Make; CI validate.yml | openproject.py, run-preflight.py | specific |  |
| `sdk-release-upload.py` | 342 | uploads a DokuLab package release | Make | collection-adoption.py, sdk-release.py | generic | the SDK repositories' releases; no second consumer runs it (uploads happen here); own redirect guard, redaction (H2, R1) |
| `sdk_release_check.py` | 316 | checks a release's wheel and sdist against the tag | Make; named in `sdk-release-upload.py` | sdk-release.py | duplicates a package | doku-engineering's release check (registry: four copies, three contents); 0.1.0 not published yet |
| `secrets.py` | 305 | secret-store entry point on doku-secrets | Make; named in Ansible; named in `docs-maps.py`, `ensure-secrets.py`, `garage-buckets.py`, `garage-selftest.py` +14 | agent-worker.py, argocd.py, authentik.py +18 | duplicates a package | wraps doku-secrets; audit A1-07/D7 (not read again here) |
| `sso-check.py` | 329 | signs in to every application through Authentik | Make | authentik.py, collection-adoption.py | specific | own client (H1, H2) |
| `stage-a-inputs.py` | 115 | Stage A credential delivery | Make; CI validate.yml | stage-a-inputs.py | specific (legacy root, guarded) | Make targets behind `LEGACY_ENDPOINT_GUARD` |
| `switch-snmp-auth.py` | 20 | prints the switch's snmp_exporter sign-in | named in Ansible | observability.py | specific | called by the `alloy_agent` role |
| `tailscale-proxmox.py` | 88 | token injection for the `pve-tailscale-routers` root | Make | tailscale-auth.py | specific (legacy root, guarded) | Make targets behind `LEGACY_ENDPOINT_GUARD` |
| `theme.py` | 126 | writes the shared design tokens | Make; named in `wiki-admin.py`, `wiki-browser-check.py`, `wiki-export.py` | netbox.py, theme.py, wiki.py | specific |  |
| `tofu-plan-policy.py` | 61 | refuses a plan that a root must never make | Make | pve-media.py | specific |  |
| `truenas-apps.py` | 315 | TrueNAS apps as files | Make; named in `truenas-storage.py` | truenas.py | specific | TrueNAS `connect`, job wait (T1) |
| `truenas-storage.py` | 415 | TrueNAS storage as code | Make; named in Ansible; named in `check-quality.py` | pbs.py, truenas-storage.py | specific | TrueNAS `connect`, job wait (T1) |
| `truenas-vms.py` | 634 | TrueNAS VMs as files | Make; named in Ansible; named in `pbs-iso.py` | truenas-vms.py | specific | TrueNAS `connect` (T1) |
| `verify-recovery-kit.py` | 101 | verifies a decrypted recovery kit of legacy roots | — | recovery-kit.py | dead | no Make, CI, role or script caller; only its test and archived docs name it; its `ROOTS` are legacy roots |
| `wiki-admin.py` | 1093 | configures Wiki.js through its API | Make; named in `wiki-browser-check.py`, `wiki-export.py` | authentik.py, theme.py, wiki.py | specific | own client (H1) |
| `wiki-browser-check.py` | 458 | what a reader's browser shows of the wiki | Make | wiki-browser.py | specific | redaction (R1) |
| `wiki-export.py` | 1602 | the program's documentation tree for the wiki | Make; CI harness-wiki-publish.yml, validate.yml; named in Windmill; named in `check-quality.py`, `wiki-admin.py` | forgejo-external-wiki.py, service-integration.py, wiki.py | specific | reads the other repositories itself; they need no copy |
| `windmill-admin.py` | 269 | Windmill administration | Make; named in Windmill | authentik.py, collection-adoption.py, wiki.py +1 | specific | own client (H1) |
| `windmill-configure.sh` | 36 | Windmill CT host-key trust and convergence | Make | — | specific (legacy root, guarded) | `pve-core-windmill` root; approval variable, no legacy guard |
| `windmill-plan.py` | 86 | creation of the Windmill CT | Make | windmill.py | specific (legacy root, guarded) | Make targets behind `LEGACY_ENDPOINT_GUARD` |

<!-- 84 files, 31164 lines; openproject* 7891 -->

### Repetition inside the repository

The IDs are used in the table's notes. Line numbers are at `bec92b7f`.

#### OpenProject tooling (first)

| # | Mechanism | Occurrences (file: function, lines) | Lines in copies |
|---|---|---|---|
| O1 | reading a whole HAL collection page by page | `openproject_api.py: Client.pages` 308–329 (22, the shared one); copies: `openproject-export.py: Reader.whole` 110–136 (27), `openproject_ready.py: _results` 98–119 (22), `openproject-admin.py: collection` 215–237 (23), `openproject_dispatch.py: pool_work` 383–403 (21) | 93 in 4 copies |
| O2 | "`users/me` must be this role's login" | `openproject_api.py: identity` 366–374 (shared); `openproject_ready.py: lead_identity` 274–282 (9), `openproject-export.py: identity` 153–162 (10) | 19 in 2 copies |
| O3 | local state file and run lock | `openproject_cycle.py: load_state, save_state` 312–348 (35), `_locked` 638–661 (24); `openproject_dispatch.py: load_state, save_state` 301–348 (43), `locked` 352–364 (13) | see L1 |
| O4 | urllib transport with a redirect policy | `openproject_api.py: urllib_transport, SafeRedirects, _origin, RedirectRefused` (36), `openproject_web.py: urllib_transport, _Redirect` (10), `openproject_mcp.py: bounded_transport` (23) | see H2 |
| O5 | DokuLab policy inside the client | `openproject_api.py`: the token-variable allowlist (`ADMIN_TOKEN_ENV`, `MIGRATION_TOKEN_ENV`, `ROLE_TOKEN_ENVS`, lines 49–52, checked in `Client.__init__` 227); `identity`'s default refusal names "role DokuLab Migration" (372). `MIGRATION_TOKEN_ENV` exists only for the retired `openproject-migrate.py` (the module's own docstring, line 10) | 6 lines; this is a boundary problem more than a size problem |

O1 matters more than its size. The four copies apply **three different completeness rules**:
- export and admin refuse a total that is missing, changes during the read or is not met exactly;
- dispatch refuses a short page but does not check that the total stays the same;
- ready records a problem and goes on with a partial list.

`Client.pages` itself ends quietly on a short page and records the path in `short_pages`. A fix to one rule does
not reach the others.

#### Across the scripts

| # | Mechanism | Occurrences (file: function, lines) | Lines in copies |
|---|---|---|---|
| H1 | JSON over urllib: encode the body, set the headers, open, read the error body, decode JSON, map the status | `authentik-admin.py: call` 29–47 (19), `windmill-admin.py: call` 50–68 (19), `forgejo-external-wiki.py: Api.call` 86–104 (19), `media-connect.py: call` 78–95 (18), `wiki-admin.py: send` 131–147 (17), `garage-buckets.py: call` 55–71 (17), `ci-collector.py: get` 157–172 (16), `sdk-release-upload.py: get` 115–129 (15), `netbox-sync.py: http` 125–136 (12), `sso-check.py: request` 42–53 (12), `home-assistant-config.py: api` 52–59 (8), `homepage-jellyfin-key.py: call` 17–24 (8) | 180 in 12 copies |
| H2 | redirect guard (whether a token may follow a redirect) | never follow: `sso-check.py: NoRedirect` (3), `openproject_web.py: _Redirect` (3), `garage-selftest.py: NoRedirect, opener` (10); same origin only: `forgejo-external-wiki.py: SameOrigin, opener` (11), `sdk-release-upload.py: NoRedirectElsewhere` (8), `ci-collector.py: _Redirects, RedirectRefused` (13), `openproject_api.py: SafeRedirects, _origin, RedirectRefused` (26) | 74 in 7 copies, 2 policies |
| L1 | local JSON state written atomically, and an exclusive run lock (`fcntl.flock`) | write: `openproject_cycle.py: save_state` (20), `openproject_dispatch.py: save_state` (17), `pbs-proxmox.py: write_json` 83–97 (15), `ci-collector.py: write_json` 535–539 (5), `merge-gate-report.py: write` 625–628 (4, inline); lock: `openproject_cycle.py: _locked` (24, waits), `openproject_dispatch.py: locked` (13, does not wait), `disposable-vm.py: acquire` 301–314 (14, waits), `ci-collector.py` 576–582 (7, inline) | 119 in 9 copies |
| T1 | TrueNAS session through the exporter's client, and waiting for a TrueNAS job | `connect`: `truenas-apps.py` 40–48, `truenas-storage.py` 53–61, `truenas-vms.py` 270–278 (9 each); `wait`: `truenas-apps.py` 229–237 (9), `truenas-storage.py` 357–366 (10) | 46 in 5 copies |
| X1 | git hardening in shell: `neutralize` (overrides every filter and diff driver git sees) and `clean` (removes control characters) | `lead-integrate.sh` 229–258 and `lead-cleanup.sh` 73–102: `neutralize` is identical (`diff`: only the call site differs), `clean` is identical (one line) | about 31 in 2 copies |
| I1 | loading a hyphenated script as a module (`importlib.util.spec_from_file_location`) | 14 sites in 11 files: `grafana-dashboards.py:22`, `ci-collector.py:543`, `docs-maps.py:431`, `os-patching.py:179`, `pbs-capacity.py:477`, `pbs-restore-test.py:53`, `sdk-release-upload.py:73`, `truenas-*.py` (3, in T1), `pbs-keys.py:69`, `wiki-admin.py:850`, `merge-gate-report.py:523`, `wiki-browser-check.py:440` | about 56 (4 per site) |
| R1 | removing known secret values from a text | `media-connect.py: redact` (4), `sdk-release-upload.py: redact` (5), `wiki-browser-check.py: Browser.mask` (7) | 16 in 3 copies |
| E1 | `die(message)`: print `<tool>: message` to stderr, exit | 10 scripts (`authentik-admin`, `windmill-admin`, `forgejo-external-wiki`, `garage-buckets`, `home-assistant-config`, `netbox-sync`, `pbs-iso`, `truenas-apps`, `truenas-storage`, `truenas-vms`) | 30 in 10 copies |

The copies have already drifted apart:
- **H1**: only `media-connect` redacts the error body. `authentik-admin` turns a network error into `(None, text)`,
  while the others raise. Timeouts range from 20 to 120 seconds.
- **H2**: the same-origin copies compare different things. `forgejo-external-wiki` resolves a relative target first.
  `sdk-release-upload` compares the raw target, so it refuses a relative redirect. `ci-collector` guards only a
  request that carries a token, and also requires https.
- **L1**: only `pbs-proxmox` calls `fsync` before the rename. `ci-collector` uses a fixed `.tmp` name, which is safe
  only because it writes under its lock. The two `wait` copies in T1 allow 30 and 10 minutes and end with `die` and
  with `raise` respectively.
- **R1**: only `wiki-browser-check` also removes the JSON-escaped forms of a value.

Already resolved by earlier work, and still holding: audit D5 (the six Proxmox read clients are now one,
`proxmox_read.py`, with 6 importers) and D6 (the metrics push is now one, `job_metrics.py`, with 7 importers). Both are
guarded by `tests/shared-clients.py` and `tests/collection-adoption.py`. Audit D9 is stale: the second consumer of
`garage-selftest.py`'s S3 signer was `plane-objects.py`, which was removed with Plane, so the signer now has one
consumer and no repetition.

## Inferences

The proposals: estimates from the measured spans, not yet proven by a move.

### Proposal

Each line is one possible work package. The sizes are estimates measured from the spans above.

| # | Smallest move | Removed here | Added | If not done |
|---|---|---|---|---|
| O1 | One strict reader, `openproject_api.whole(get, path, …)`: the total must be stated, stay the same and be met exactly, ids must be distinct, and the page count is bounded (export's rule, the strictest). It takes a getter, so `openproject-admin` (web session) and `ready` (results nested in the query) can use it. ready's tolerance of a partial list becomes an explicit `partial_ok`, or goes. | ~80 | ~30 | Four completeness rules for one question; the next fix lands in one copy |
| O2 | `openproject_api.identity(…, login=…)` checks the login as well | ~14 | ~4 | Small. Do it together with O1 |
| O5 | Move the token-variable allowlist and the role wording out of `openproject_api.py` into the callers (or `openproject_config`), and drop `MIGRATION_TOKEN_ENV` together with its tests | ~8 | ~4 | The client stays tied to DokuLab's roles: it cannot be extracted without editing it |
| L1 | `scripts/local_state.py`: `write_json_atomic(path, data)` (private temporary name, `fsync`, rename, clean-up) and `exclusive(path, wait=0)` (flock, optional deadline), used by cycle, dispatch, disposable-vm, ci-collector, pbs-proxmox and merge-gate-report | ~100 | ~40 | Durability differs per tool (one of five fsyncs); two lock semantics written four times |
| H1+H2+R1 | `scripts/http_json.py`, a shared module beside `proxmox_read.py` (no new package): <code>request&#40;method&#44; url&#44; &#42;&#44; body&#124;form&#44; headers&#44; expect&#44; timeout&#44; opener&#41;</code> returns (status, decoded body); <code>opener&#40;redirects&#61;&#34;never&#34;&#124;&#34;same&#45;origin&#34;&#44; cookies&#61;False&#41;</code>; `redact(text, values)` with the JSON-escaped forms. Move the 12 H1 callers, the 7 H2 guards (`openproject_api` keeps its transport but takes the guard) and the 3 R1 copies | ~210 | ~70 | Whether a token follows a redirect is decided in seven places under two policies; error bodies are redacted in one of twelve |
| T1 | `scripts/truenas_session.py`: `connect()` and `wait(session, job, what, minutes)` | ~40 | ~20 | Small, but the next TrueNAS script makes a fourth copy |
| X1 | `scripts/lib/git-safe.sh` (`neutralize`, `clean`), sourced by `lead-integrate.sh` and `lead-cleanup.sh`. It must be read from the same trusted tree that the caller runs from, so `lead-integrate.sh`'s copy of the gate must include it. The alternative is a test that both copies stay identical | ~31 | ~33 | Net line count about zero. The value is one definition of a security guard |
| I1 | `load_script(name)` in a tiny module beside `proxmox_read.py` | ~42 | ~8 | Cosmetic. Only worth doing together with another change to those files |
| E1 | **not proposed**: three lines per script, and a shared `die` would add an import for each | — | — | nothing |

Order, by value per line moved: O1 (with O2 and O5), then L1, then H1+H2+R1, then T1. X1 and I1 only when those files
change for another reason.

#### OpenProject tooling: package or policy

| Part | Files | Lines | What it is |
|---|---|---|---|
| Reusable client and model | `openproject_api.py`, `openproject_mcp.py`, `openproject_text.py`, `openproject_web.py` | 1,681 | API v3 (HAL, retries, pagination, forms, lockVersion), the MCP endpoint, text neutralisation for OpenProject's renderer, the admin web session (bound to 18.0.1) |
| This program's policy (stays here) | `openproject_config.py`, `_checklist`, `_checks`, `_text_check`, `_ready`, `_cycle`, `_dispatch`, `openproject-structure.py`, `-admin.py`, `-export.py` | 6,210 | `structure.yaml`, the roles and permission table, the lead's cycle, the dispatcher, the export |

**No new package now.** The registry names no second consumer: every OpenProject tool runs from this repository as
the lead's account. The sibling repositories have OpenProject subprojects but no tooling of their own. `doku-plane`
is the precedent: it was extracted with this repository as its only consumer and is now archived with no consumer
at all. The move that keeps the option open costs nothing: O5 and O1 leave the four client files with no DokuLab
policy, so extracting them later is a file move. Do it when a second repository has to call OpenProject itself, for
example the sandbox or a `doku-engineering` command. If nothing changes, nothing breaks.

#### Packages

- `sdk_release_check.py` duplicates `doku-engineering`'s release check (the registry says: four copies with three
  contents). It becomes a pin and an import once `doku-engineering` 0.1.0 is published. Until then, no move.
- `secrets.py` wraps `doku-secrets`: see audit part 1, A1-07.
- `netbox-sync.py` and `disposable-vm.py` use `doku-netbox`. They need no move. `netbox-sync.py`'s own `http()` (H1)
  serves only the prune and the superuser token's calls.

### Dead files

Listed only; nothing was deleted with the inventory.

- `scripts/verify-recovery-kit.py` (101 lines): **deleted on 2026-12-10** with its test and the `recovery-check` target (the operator's decision on WP #361). No Make target, workflow, role or script called it. Only
  `tests/recovery-kit.py` and archived documents (`docs/archive/codex-2026/`) name it. Its `ROOTS` are legacy roots
  (`deb13-monitoring`, `pve-compute-forgejo-runner`, …).
- Inside a live file: `openproject_api.MIGRATION_TOKEN_ENV`, accepted for the retired `openproject-migrate.py` (O5).

## Open questions

- Whether `check-quality.py` overlaps `doku-engineering`'s convention checks can't be decided from this
  repository's documents.
- `secrets.py` and `ensure-secrets.py` were not read (see Method).
