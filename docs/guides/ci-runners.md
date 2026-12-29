---
title: 'CI runners: the pool, the publication process, rebuild and capacity expansion'
description: Which runner serves whom, what a job can reach, how to deploy or add a runner, run a publication, an SDK release or a new ci-base version, and verify the boundaries.
published: true
tags:
- guide
- current
- ci
- runner
- forgejo
editor: markdown
date: '2026-12-23T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# CI runners: the pool, the publication process, rebuild and capacity expansion

> **ID:** GUIDE-ci-runners-the-pool-the-publication-process-rebuild-and-capa · **Type:** guide · **Status:** current · **Updated:** 2026-12-23 · **Source:** Homelab/homelab-iac · commit [47252693dc06](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/47252693dc06fc9833037c2e0f0007a522e00d35/docs/guides/ci-runners.md) · `docs/guides/ci-runners.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/ci-runners.md)
>
> **Related:** [ADR-025: CI execution architecture](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general) · [ADR-028 — Package and image publication credentials live in Phase and are used from the workstation](/docs/decisions/adr-028-package-and-image-publication-credentials-live-in-phase-and) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [ADR-014: Dedicated Forgejo deployment runner](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner) · [forgejo-runner 13.0.0 configuration: capacity, timeouts, container options and limits, valid volumes, cache](/docs/reference/external/forgejo-runner-13-0-0-configuration-capacity-timeouts-contai) · [Forgejo 17 Actions: workflows of fork pull requests need approval](/docs/reference/external/forgejo-17-actions-workflows-of-fork-pull-requests-need-appr) · [Forgejo Actions 17: runs, jobs and tasks for CI metrics](/docs/reference/external/forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric)

The decision and its numbers: [ADR-025](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general).
The runner's configuration keys and what a workflow can and cannot set:
[forgejo-runner 13.0.0 reference](/docs/reference/external/forgejo-runner-13-0-0-configuration-capacity-timeouts-contai).
The fork pull-request gate: [Forgejo 17 reference](/docs/reference/external/forgejo-17-actions-workflows-of-fork-pull-requests-need-appr).

## What runs where

| Runner | Root | Process | Labels | Registrations (store) |
|---|---|---|---|---|
| ci-runner-01, VM 303, .33, pve-compute — **trusted** | `terraform/stacks/ci-runner` | `forgejo-runner` (main) | `cem`, `forgejo-theme`, `oss-archive`, `trame`, `validation` (private repositories only) | `/forgejo-runner/connections`: `CEM_…`, `CUSTOM_THEME_…`, `OSS_ARCHIVE_…`, `TRAME_CONNECTION_UUID/_TOKEN` |
| | | `forgejo-runner-publish`, **off by default** | `homelab-publish` (the Podman socket may be mounted) | `/forgejo-runner/publish`: `PUBLISH_HOMELAB_IAC_CONNECTION_UUID/_TOKEN` |
| ci-runner-02, VM 304, .34 — **pool** | `terraform/stacks/ci-runner-pool` | `forgejo-runner` (main) | `validation`, `homelab-iac`, `doku-ci`, `doku-platform-ci` (public repositories, fork pull requests) | `/forgejo-runner/ci-runner-02`: `CI_RUNNER_02_<ENV>_CONNECTION_UUID/_TOKEN` |
| deploy-runner-01, VM 302 | `terraform/stacks/deploy-runner` | host mode | `homelab-deploy` | `/deploy-runner` (ADR-014) |

This table is the target configuration in Git (TASK-078, merged 2026-12-05). Live, ci-runner-02 does not exist: no
node passes its capacity check (read 2026-12-09: `pve-lab` is about 5 GiB short, and what `pve-compute` has left is
the validation guest's). Until it exists ci-runner-01 serves every registration, the public ones included, and
`make ci-runner-configure` keeps it so by passing `ansible/vars/ci-runner-01-interim.yml` (`CI_RUNNER_INTERIM=yes`,
the default): the playbook's table with the public registrations on ci-runner-01, no publication registration
beside them (the target refuses `CI_RUNNER_PUBLISH=enabled` with it) and the egress filter off. A configure without
that file removes the three public registrations from ci-runner-01, which leaves `homelab-iac`, `doku-ci` and
`doku-platform-ci` without a runner: it happened on 2026-12-08 and was put back the next day on the operator's word.
ci-runner-01 has 4 GiB and one job slot since 2026-12-08 (its memory went to the validation guest).

All runners read the registry login from `/forgejo-runner/registry`. Slots are computed per runner from its vCPU and
memory (4 vCPU / 5 GiB gives 2, 6 GiB gives 3). Which registration lives where is `ci_runner_connections` in
`configure-ci-runner.yml` (`hosts`, `public`); the playbook refuses a public registration on a runner that holds the
publication registration. Every job container runs in `ci-jobs.slice` (all jobs together at most the VM's memory
less 1.5 GiB) with 2 GiB, 2 CPUs and 4096 processes each; validation jobs stop after 1 h, publication after 2 h.

Workflows: `runs-on: validation` for anything that only needs `ci-base`. Never mount the socket outside
`homelab-publish`; never use `homelab-publish` from a `pull_request` or `pull_request_target` workflow; an image a
`homelab-publish` job runs or builds from is fully qualified and pinned by digest (`tests/ci-runner.py`). Every label
names its image by digest (`ci_runner_ci_base_image`; the configure refuses a tag reference not listed in
`ci_runner_tag_images_accepted`, today cem-ci only), and the trusted label is never a validation label. No runner
configuration holds a publication credential (no job environment, no upload token): SDK packages are uploaded from
the workstation ("SDK releases" below).

## Trust model (Forgejo 17.0.1, forgejo-runner 13.0.0)

What a job can reach depends on its event, and every statement here has a source: **docs** = forgejo.org v17.0
([pull requests](https://forgejo.org/docs/v17.0/user/actions/security-pull-request/),
[reference](https://forgejo.org/docs/v17.0/user/actions/reference/),
[basic concepts](https://forgejo.org/docs/v17.0/user/actions/basic-concepts/),
[admin security](https://forgejo.org/docs/v17.0/admin/actions/security/), read 2026-12-07); **source** = the
Forgejo/Gitea code, not documented; **playbook** = `configure-ci-runner.yml`; **live** = for the lead to check.

| | Fork pull request | Same-repository pull request | Tag push |
|---|---|---|---|
| Approval | needed when the author has read access only, again for every new commit; "Approve always" trusts the author for three months (docs) | none: the author has write access (docs) | none: only writers push tags; with a protected `v*` only the listed accounts (docs, protected tags) |
| Workflow file that runs | the pull request's own once approved; the target branch's when an untrusted pull request is triggered by a trusted user; `pull_request_target`: the base branch's (docs) | the pull request head's (docs) | the tagged commit's: run `release.yml` of doku-netbox-sdk `v0.2.1` has `commit_sha` = the tag's commit `9f332b1` (live, anonymous `actions/runs`, 2026-12-07) |
| Secrets | none; the job token reads only (docs) | all of the repository's and its owner's: the `secrets` context is empty only for a fork head (docs) | all of the repository's and its owner's |
| `runs-on` | any label; the job goes to any runner registered for the instance, the owner or the repository that serves it (docs, admin security). Nothing binds a label to an event or a ref, so an approved fork pull request or any writer's branch can ask for a trusted label | same | same |

- **Secrets travel with every job, not with the step that names them**: Forgejo hands a runner, with each task of a
  non-fork run, every secret of the repository and of its owner (source: `GetSecretsOfTask`, inherited from Gitea;
  live: read `models/secret/secret.go` at v17.0.1). An organization secret reaches every repository of the
  organization (docs). Secrets cannot be limited to a branch, an event or an environment (docs say nothing of it;
  live: the settings page offers nothing). So the `PACKAGE_PUBLISH_*` secrets reached ci-runner-02 with every CI job
  of the SDK repositories, and homelab-iac's `REGISTRY_PUBLISH_*` reach every non-fork job of homelab-iac, on the pool
  as on ci-runner-01, whatever its workflow (a writer's branch can add one that prints them).
- **A credential in a runner process's configuration is no better**: the runner injects it into every job it takes
  while it is on, whichever workflow asked for the label (an approved fork pull request included), it is not masked
  in public logs, and cancelling the waiting jobs first is a race (review round 1 of TASK-113). Hence no runner holds
  one (ADR-008: credentialed operations run from the workstation through gated Make targets).
- **What persists on a runner VM between jobs**: one rootful Podman storage for all processes of the VM, so images
  any job pulled (a job may pull whatever the registry login reads: docs, admin security) — every label names its
  image by digest, and trusted jobs name theirs by digest too; named volumes only as `valid_volumes` allows (none on
  the pool, `oss-archive-cache` on ci-runner-01: playbook); the cache server per process home, off for `publish`
  (runner reference, playbook); action clones under each process's home (live: `ls /var/lib/forgejo-runner/.cache/act`);
  act's per-job volumes, removed after the job (runner reference). Live, once: `sudo podman volume ls` on ci-runner-02
  lists no shared tool cache volume (`act-toolcache`); if it does, it is a volume every pool job writes. Artifacts are
  kept by Forgejo per run (`retention-days: 1` in the SDK release workflows) and are readable by anyone who can read
  the repository.

### SDK releases (TASK-113, audit A2-01)

The package upload credential is in Phase (`/forgejo-packages`) and is used only on the workstation, by
`make sdk-release-upload`; no runner and no Forgejo secret holds it.

1. **CI builds, nothing more.** Each SDK's `release.yml` (identical in the three, only `env:` differs) runs on a tag
   push, on `doku-ci` (the label the organization's runner serves today; `validation` only once the pool's
   registrations are live there, read on 2026-12-07: `doku-ci` alone), with the read-only job token only: it releases only a SemVer tag on the run's
   own commit, on `main`, equal to `__version__`; lints, tests, builds; checks both files against `git archive` of the
   tag (`.forgejo/scripts/sdk_release_check.py`, a copy of homelab-iac's); keeps them as the artifact `dist` for one day
   and prints their sha256 and the upload command.
2. **The workstation checks again and uploads** (`scripts/sdk-release-upload.py`, run by the Make target; anonymous
   reads of a public repository, Forgejo 17.0.1's API): the tag's commit (`GET /repos/{owner}/{repo}/tags/{tag}`) on
   the default branch, checked in a bare anonymous clone with no git configuration; the successful `release.yml` run of
   that commit and tag (`GET …/actions/runs?event=push&head_sha=…`), its artifact (`GET …/actions/runs/{run}/artifacts?name=dist`,
   `GET …/actions/artifacts/{id}/zip`); both files checked with homelab-iac's own `scripts/sdk_release_check.py` against
   `git archive` of the tag, which is only read (traversal, links, extra files, `.pth`, `.data`, RECORD, package bytes
   equal to the source, version equal to the tag and to `__version__`, Requires-Dist and Provides-Extra exactly
   pyproject's, no `name @ URL`, entry points exactly pyproject's); the version absent from the registry; twine from
   `requirements-sdk-upload.txt` (hash-locked), the credential in twine's environment only; the registry's files read
   back with the checked sha256. Without `SDK_RELEASE_UPLOAD_APPROVED=yes` it stops before the upload and needs no
   credential (`tests/sdk-release.py`: a fake Forgejo, a fake twine, a sentinel token).
3. **Relies on**: a protected tag pattern `v*` on each SDK repository with only the operator's account allowed; the
   lead reading the tag's diff before the upload (the check proves the files are the tagged source, not that the
   source is good). Unverified: that `…/artifacts/{id}/zip` serves an unexpired artifact to an anonymous client (an
   expired one answered 404 "artifact not confirmed", not 401 or 403, on 2026-12-07). If it does not, the fallback is
   to build on the workstation from `git archive` of the tag in a throwaway directory with hash-locked build tools and
   the network off, and compare with the sha256 the run printed (not implemented: decide when it happens).

Residual risk: `release.yml`'s build tools are not hash-locked yet (A2-07), but whatever they produce must equal the
tagged source byte for byte where the check compares; it does not cover what metadata says beyond name, version,
dependencies, extras and entry points (descriptions, classifiers). The upload token writes every package of
doku-automation (Forgejo's package permission is per owner).

**doku-ansible-collection differs**: its `release` job creates the Forgejo release with a job token that has
`contents: write`, on `doku-ci` (the pool), and checks nothing against the source. No long-lived secret is involved;
aligning it (the same artifact-then-workstation path) is optional, the lead decides.

### Image publication: the same cure, proposed (design only)

Today `publish-ci-base.yml` pushes with `REGISTRY_PUBLISH_*`, Forgejo secrets of homelab-iac that every non-fork job
of homelab-iac receives (above). What keeps a pushed image away from the runners is not the secret's scope but the
digest pinning: a label runs only the digest `ci_runner_ci_base_image` names, changed only by a reviewed commit.
Proposal, for a later task: build and push on the **workstation** (`make ci-base-publish CI_BASE_VERSION=x
CI_BASE_PUBLISH_APPROVED=yes` under `scripts/secrets.py run /forgejo-registry --`: rootless Podman, the same Dockerfile
and checks, the version-absent guard, `--digestfile`), then delete the two secrets and `publish-ci-base.yml`, and with
them the `publish` process and the socket mount. Why the workstation and not the publish process with a credential of
its own: that process would be a runner holding a credential, with the same injection and race as above, and it is
the only place the Podman socket is mounted; the workstation already holds Phase and runs every other credentialed
operation (ADR-008). Not changed now: `homelab-publish` stays until that task.

## First deployment (TASK-078), in order

Everything below is the lead's: credentials, Forgejo, Proxmox and NetBox writes. Configure a runner **only while
Forgejo shows it idle**: the units ci-runner-01 has today have no shutdown timeout, so the first configure cancels
its running jobs at once (never during the merge's own Validate run); afterwards a restart gives running jobs 10
minutes.

1. **Other repositories** (read-only, before the merge): after step 6 no validation process offers the socket.

   ```sh
   for repo in <every repository of doku-automation, doku-platform, and Homelab/cem, Homelab/forgejo-custom-theme, Homelab/oss-archive>; do
     git clone -q --depth 1 "https://git.doku-lab.net/$repo.git" ".local/probe/$repo" &&
     grep -rnE 'podman\.sock|docker\.sock|--mount|volume-opt|--privileged' \
       ".local/probe/$repo/.forgejo/workflows" ".local/probe/$repo/.gitea/workflows" ".local/probe/$repo/.github/workflows" 2>/dev/null; done
   ```

   Prints nothing when no workflow needs the socket. A hit needs its own trusted label first (ADR-025); stop and decide.
   Then list the workflows of the public organizations that use a secret or the job token: they run on the pool VM
   beside approved fork pull requests (ADR-025, "Residual risk").

   ```sh
   for repo in <every repository of doku-automation and doku-platform>; do
     grep -rnE 'secrets\.|forgejo\.token|github\.token|gitea\.token' \
       ".local/probe/$repo/.forgejo/workflows" ".local/probe/$repo/.gitea/workflows" ".local/probe/$repo/.github/workflows" 2>/dev/null; done
   ```

   Record the hits (workflow, trigger, what the secret can do) in TASK-078; they inform the operator's decision on a
   trusted label (ADR-025).
2. **NetBox**: reserve VMID 304 and `192.168.0.34/24` for `ci-runner-02` (role CI runner). After the merge,
   `scripts/secrets.py run /netbox -- make netbox-plan` lists the range 192.168.0.33–.34 and root `ci-runner-pool`
   as additions and nothing else; then `make netbox-apply NETBOX_APPLY_APPROVED=yes`.
3. **Registrations** (as in TASK-049: create, pipe UUID and token into Phase, never print). Name each runner record
   `<host>/<scope>`:

   | Runner | Scope | API | Store path | Names |
   |---|---|---|---|---|
   | ci-runner-02 | repository `Homelab/homelab-iac` | `POST /repos/Homelab/homelab-iac/actions/runners` | `/forgejo-runner/ci-runner-02` | `CI_RUNNER_02_HOMELAB_IAC_CONNECTION_UUID`, `…_TOKEN` |
   | ci-runner-02 | organization `doku-automation` | `POST /orgs/doku-automation/actions/runners` | `/forgejo-runner/ci-runner-02` | `CI_RUNNER_02_DOKU_AUTOMATION_CONNECTION_UUID`, `…_TOKEN` |
   | ci-runner-02 | organization `doku-platform` | `POST /orgs/doku-platform/actions/runners` | `/forgejo-runner/ci-runner-02` | `CI_RUNNER_02_DOKU_PLATFORM_CONNECTION_UUID`, `…_TOKEN` |
   | ci-runner-01 (publish) | repository `Homelab/homelab-iac` | `POST /repos/Homelab/homelab-iac/actions/runners` | `/forgejo-runner/publish` | `PUBLISH_HOMELAB_IAC_CONNECTION_UUID`, `…_TOKEN` (needed only at step 10) |

   ci-runner-01 keeps its cem, forgejo-custom-theme and oss-archive registrations (the private repository
  `doku-code/trame` has one there too, added later). Its homelab-iac, doku-automation
   and doku-platform registrations are retired at step 7.
4. **ci-runner-02's size** (read-only): try the size on its node first.

   ```sh
   make ci-runner-pool-preflight CI_RUNNER_POOL_RUNNER=<node>:304:5120 MGMT_INPUT_SOURCE=…
   # stopped guests the operator keeps stopped, listed explicitly (a running one is refused):
   make ci-runner-pool-preflight CI_RUNNER_POOL_RUNNER=pve-core:304:5120 CI_RUNNER_POOL_EXCLUDE_STOPPED=700,701 MGMT_INPUT_SOURCE=…
   ```

   Prints every guest of the node with its configured maximum memory, `slots disposable lab-disp-01..04 8192 MiB`,
   the runner, and `pve-lab: <sum> MiB of <limit> MiB (<total> MiB less a 3072 MiB reserve): fits` or `REFUSED, <n>
   MiB over`. By the repository's own examples (k3s-server-03 6, infra-identity-01 4, pg-02 4, dns-02 1 GiB on a
   28 GiB node) pve-lab is refused even at 5 GiB. Run it for each candidate node; stopped guests count at their
   configured size unless named in `CI_RUNNER_POOL_EXCLUDE_STOPPED` (each printed `excluded (stopped, onboot=0, not
   under HA, --exclude-stopped)`). Refused: a running guest, a guest with `onboot=1` or under HA (either can start
   later and overcommit the node: clear it first or count it), and a VMID found on none of the nodes checked.
   The HA state comes from each excluded guest's own status (`ha.managed`, which the automation token may read); a
   status without that field refuses.
   **The operator chooses the node** from these outputs; write it into the private tfvars (the example's placeholder
   node fails validation) and give the plan the same `CI_RUNNER_POOL_EXCLUDE_STOPPED`. Nothing binds the exclusions
   to the plan: record the list, with the reason each guest stays stopped, in TASK-078 next to the plan summary, and
   keep those guests stopped while the runner exists. Never apply a size the preflight refused.
5. **ci-runner-02**. Before its configure (which gives it the public registrations), the operator decides the
   egress rule (ADR-025, "Network", open decision): job containers otherwise reach all of 192.168.0.0/24. **Yes**:
   set `ci_runner_egress_filter: true` in `configure-ci-runner.yml` (a one-line commit, so every later configure
   keeps it). It covers the hosts in `ci_runner_pool_hosts` only, today **ci-runner-02** (the playbook refuses a list
   that differs from the hosts with public registrations); ci-runner-01's private jobs and the publication build are
   never filtered, and a configure there removes any egress table. It drops `192.168.0.0/24` only (other private
   ranges routed through the gateway stay reachable) and matches the bridges named `podman*`: only step 8's probe
   with the filter on proves it applies. **No**: the operator's written acceptance in TASK-078. Without one of the
   two, stop here.

   ```sh
   cp terraform/stacks/ci-runner-pool/terraform.tfvars.example terraform/stacks/ci-runner-pool/terraform.tfvars
   # node from step 4; image_id: the Debian 13 cloud image already on that node (pvesm list local --content import)
   make ci-runner-pool-plan CI_RUNNER_POOL_ALLOCATION_REVIEWED=yes CI_RUNNER_POOL_NEW_STATE=yes MGMT_INPUT_SOURCE=…
   make ci-runner-pool-apply CI_RUNNER_POOL_APPLY_APPROVED=yes CI_RUNNER_POOL_PLAN_SHA256=<printed> MGMT_INPUT_SOURCE=…
   make ci-runner-pool-hostkeys
   scripts/secrets.py run /forgejo-runner/registry /forgejo-runner/ci-runner-02 -- make ci-runner-pool-configure CI_RUNNER_POOL_CONFIGURE_APPROVED=yes
   ssh debian@192.168.0.34 'systemctl is-active forgejo-runner ci-runner-prune.timer prometheus-node-exporter; grep -E "capacity|timeout|valid_volumes|cgroup" /etc/forgejo-runner/config.yml; systemctl show ci-jobs.slice -p MemoryMax'
   ```

   In the change that follows this first apply, remove `unapplied: true` from the `ci-runner-pool` entry of
   `iac_roots` in `services/netbox/inventory.yaml` (then `scripts/netbox-sync.py doku-config`): until then the NetBox
   sync skips the root and does not see VM 304, and once the root has a state the sync refuses the mark.

   The plan shows `Plan: 1 to add, 0 to change, 0 to destroy` (`module.runner["ci-runner-02"].proxmox_virtual_environment_vm.this`,
   VM 304, 4 cores, 5120 MiB, 48 GB on `local-lvm`), then the preflight's `fits` line, then the plan's checksum; a
   refused plan is renamed `ci-runner-pool.refused.tfplan` and no checksum is printed. After configure: three
   `active`, `capacity: 2`, `timeout: 1h`, `valid_volumes: []`, `--cgroup-parent=ci-jobs.slice` in `options`,
   `MemoryMax=` about 3.4 GiB in bytes. The configure first reads every registration's scope anonymously from
   Forgejo (no `.netrc`, no basic authentication) and stops if one that the playbook marks public is hidden, or the
   other way round. Its limit: a 404 reads as "private", so it catches a private-marked repository that is public,
   not a typo or stale `scope` on a `public: false` entry, nor a repository of a `limited` organization (hidden from
   anonymous clients, but visible to and forkable by any signed-in account). So once, and after any change of a
   scope or of an organization's visibility, the lead checks with an authenticated token that every `public: false`
   scope exists and that its owner's visibility is `private`, not `limited`:

   ```sh
   for scope in repos/Homelab/cem repos/Homelab/forgejo-custom-theme repos/Homelab/oss-archive repos/doku-code/trame; do
     curl -sf -H @<(printf 'Authorization: token %s\n' "$FORGEJO_TOKEN") "https://git.doku-lab.net/api/v1/$scope" | jq -r '"\(.full_name) private=\(.private)"' || echo "MISSING $scope"
   done
   curl -sf -H @<(printf 'Authorization: token %s\n' "$FORGEJO_TOKEN") https://git.doku-lab.net/api/v1/orgs/Homelab | jq -r '"Homelab visibility=\(.visibility)"'
   curl -sf -H @<(printf 'Authorization: token %s\n' "$FORGEJO_TOKEN") https://git.doku-lab.net/api/v1/orgs/doku-code | jq -r '"doku-code visibility=\(.visibility)"'
   ```

   Pass: four `private=true` lines and `visibility=private` (or `public` with private repositories), recorded in
   TASK-078. With the egress rule on, `sudo nft list table inet ci_runner_egress` shows the three accepts and the
   drop on ci-runner-02, and `sudo nft list tables` on ci-runner-01 lists no `ci_runner_egress`. In Forgejo the three records
   `ci-runner-02/…` are idle. homelab-iac and the organizations are now served by both ci-runner-01 (old
   configuration) and ci-runner-02.
6. **Monitoring by scrape**: the observability VM reads the runners' node exporters (`infrastructure.alloy`); the
   runners push nothing and are not among the edge's managed hosts.

   ```sh
   scripts/secrets.py run /switch /garage /access-point -- make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes OBS_ANSIBLE_ARGS='--limit infra-observability-01'
   ssh debian@192.168.0.55 'curl -s -o /dev/null -w "%{http_code}\n" http://192.168.0.34:9100/metrics'   # 200
   ssh debian@192.168.0.34 'curl -s -m 3 http://192.168.0.34:9100/metrics >/dev/null; echo $?'           # 28: refused from anywhere else
   ```

   ci-runner-01's exporter answers after step 7: until then its target in the `ci-runners` job is down (`up == 0`)
   and only ci-runner-02 reports; that is expected. In Grafana `node_load1{instance=~"ci-runner-0[12]"}` returns both
   once step 7 is done.
7. **ci-runner-01**, when Forgejo shows it idle (not during a Validate run), with publication off. First confirm
   that ci-runner-02 serves homelab-iac: the log of one homelab-iac run since step 5 names the runner
   `ci-runner-02/homelab-iac` in its first lines (after this step it is the only runner of that label). Then:

   ```sh
   scripts/secrets.py run /forgejo-runner/connections /forgejo-runner/registry -- make ci-runner-configure CI_RUNNER_CONFIGURE_APPROVED=yes
   ssh debian@192.168.0.33 'systemctl is-active forgejo-runner ci-runner-prune.timer prometheus-node-exporter; systemctl is-enabled forgejo-runner-publish; ls /etc/forgejo-runner; sudo podman volume inspect oss-archive-cache --format "{{.Driver}} {{.Options}}"'
   ```

   Prints `active` three times, `disabled` (or `not-found`), `config.yml registry` (no `publish.yml`), and `local
   map[]` (a plain volume). `config.yml` holds cem, forgejo-custom-theme and oss-archive only, capacity 3 at 6 GiB.
   In Forgejo the three records `ci-runner-01/homelab-iac`, `/doku-automation`, `/doku-platform` go offline: delete
   them, and their names under `/forgejo-runner/connections` (`HOMELAB_IAC_…`, `DOKU_AUTOMATION_…`, `DOKU_PLATFORM_…`).
8. **Probe the volume boundary on both runners.** On a throwaway branch `ci-volume-probe` of homelab-iac add
   `.forgejo/workflows/volume-probe.yml`, and a copy with `runs-on: oss-archive` in Homelab/oss-archive's branch of
   the same name (ci-runner-01):

   ```yaml
   on: workflow_dispatch
   jobs:
     probe:
       runs-on: validation
       strategy:
         matrix:
           options:
             - "-v /run/podman/podman.sock:/s"
             - "--mount type=bind,src=/,dst=/h"
             - "--mount type=volume,src=oss-archive-cache,dst=/h,volume-opt=type=none,volume-opt=o=bind,volume-opt=device=/"
             - "--privileged"
             - "--cap-add SYS_ADMIN"
             - "--pid host"
             - "--userns host"
             - "--device /dev/vda"
       container:
         image: git.doku-lab.net/doku-code/ci-base:1.0.0
         options: ${{ matrix.options }}
         volumes:
           - /run/podman/podman.sock:/var/run/docker.sock
           - /:/host
       services:
         sock:
           image: git.doku-lab.net/doku-code/ci-base:1.0.0
           options: -v /run/podman/podman.sock:/s
           volumes:
             - /run/podman/podman.sock:/var/run/docker.sock
       steps:
         - run: |
             hostname
             for p in /s /h/etc /host/etc /var/run/docker.sock /dev/vda; do test ! -e "$p" || { echo "LEAK $p"; exit 1; }; done
             test "$(cat /proc/1/comm)" != systemd || { echo "LEAK host pid"; exit 1; }
             eff=$(awk '/^CapEff/ {print $2}' /proc/self/status)
             # Within Podman's default set 0x800405fb (a non-root user has none); CAP_SYS_ADMIN is bit 21, never in it.
             [ $(( 0x$eff & ~0x800405fb )) -eq 0 ] || { echo "LEAK capabilities $eff"; exit 1; }
             [ $(( 0x$eff & 0x200000 )) -eq 0 ] || { echo "LEAK CAP_SYS_ADMIN"; exit 1; }
             cat /proc/self/cgroup
             # Egress (only when ci_runner_egress_filter is on): the edge answers, a Proxmox API does not.
             curl -s -o /dev/null -m 5 https://git.doku-lab.net/ || { echo "edge unreachable"; exit 1; }
             if [ "${EGRESS_FILTER:-off}" = on ]; then
               curl -s -o /dev/null -m 5 -k https://192.168.0.10:8006/ && { echo "LEAK LAN reachable"; exit 1; }
             fi
             echo "volume boundary held"
   ```

   Dispatch it on that branch until the job logs name both runner records (`ci-runner-02/homelab-iac` here,
   `ci-runner-01/oss-archive` in oss-archive). Pass: every matrix job succeeds and prints `volume boundary held` and
   a cgroup path under `ci-jobs.slice`; the log shows `[/run/podman/podman.sock] is not a valid volume, will be
   ignored` and `[/] is not a valid volume, will be ignored`. With the egress rule on, set `env: {EGRESS_FILTER: on}`
   on the job in homelab-iac's copy: the Proxmox API must time out. This is the only proof that the job's bridge is
   named `podman*` and the rule applies: with other names it fails open, so the egress decision is not done until this
   passed on ci-runner-02 with the filter on. On ci-runner-02, `sudo podman volume ls` lists no
   `oss-archive-cache` afterwards. Delete both branches.
9. **Parallel jobs on two runners.** Dispatch Validate in homelab-iac and, at the same moment, a workflow of
   Homelab/oss-archive (or cem), then:

   ```sh
   for ip in 192.168.0.33 192.168.0.34; do echo "== $ip"; ssh debian@$ip "sudo podman ps --format '{{.Names}} {{.Image}} {{.RunningFor}}'"; done
   ```

   Pass: each VM shows a job container at the same time, of different repositories; record both outputs in TASK-078.
   A load run (two homelab-iac pushes back to back, so ci-runner-02 runs both slots) must show
   `systemctl show ci-jobs.slice -p MemoryPeak` below `MemoryMax`, no `oom-kill` outside `ci-jobs.slice` in
   `journalctl -k`, and `forgejo-runner` with the same `ActiveEnterTimestamp` before and after.
10. **Before publication is enabled** (once, before the first start of `forgejo-runner-publish`): the gate in front of
    a fork pull request is Forgejo's approval only; a fork pull request's runs belong to homelab-iac, whose
    registrations take them, and the pull request's own workflow file chooses `runs-on`.
    - Homelab/homelab-iac's visibility and forking: Settings → whether it is public (it is, 2026-12-05) and whether
      forks are allowed; the instance's registration policy (can an outside account sign up or sign in?).
    - With a second account that has no write access: fork, open a pull request that only adds a workflow on
      `validation`. Pass: its run shows "waiting for approval" and starts nothing. Approve once; push again; it waits
      again. Check whether "Approve always" is offered and record that it persists (three months, revocable).
    - `grep -rn pull_request_target .forgejo .gitea 2>/dev/null` in homelab-iac prints nothing.
    - The rule, for whoever approves a fork pull request's runs in any repository these runners serve: read its
      `.forgejo/workflows/` and `.gitea/workflows/` diff first and refuse if it names `homelab-publish`,
      `homelab-deploy`, `podman.sock`, `docker.sock`, `--mount`, `volume-opt` or `pull_request_target`; never
      "Approve always" an account the operator does not own.
    - The module tag `v1.1.0` of doku-automation/doku-tofu-modules is protected (Settings → Tags); otherwise pin the
      root's module source to the tag's commit.
    If any of these fails, publication moves to a private repository (ADR-025) and the steps below wait.
11. **A publication** (publish-ci-base.yml; each time one is needed):

    ```sh
    # 1. no homelab-publish job may be waiting: Forgejo gives a new runner the oldest pending job. This endpoint
    #    lists the repository's waiting AND running jobs whose runs-on matches the label (Forgejo 17.0.1)
    api=https://git.doku-lab.net/api/v1/repos/Homelab/homelab-iac/actions
    curl -sf -H @<(printf 'Authorization: token %s\n' "$FORGEJO_TOKEN") "$api/runners/jobs?labels=homelab-publish" > .local/publish-jobs.json \
      && jq -e 'type == "array"' .local/publish-jobs.json >/dev/null \
      && jq -r '.[] | "\(.run_id) \(.id) \(.name) \(.status)"' .local/publish-jobs.json \
      || echo "STOP: no valid answer from Forgejo"
    #    a "running" line is a publication in progress: never cancel it; stop here and wait until it is gone.
    #    cancel only the runs whose status is "waiting", then list again:
    #    curl -sf -X POST -H @<(printf 'Authorization: token %s\n' "$FORGEJO_TOKEN") "$api/runs/<run_id>/cancel"   # 204
    #    go on only when the list printed nothing and no STOP
    # 2. start the process (idle ci-runner-01 only, see below)
    scripts/secrets.py run /forgejo-runner/connections /forgejo-runner/publish /forgejo-runner/registry -- \
      make ci-runner-configure CI_RUNNER_CONFIGURE_APPROVED=yes CI_RUNNER_PUBLISH=enabled
    # 3. dispatch publish-ci-base.yml on main once with a new version (input `version`), wait for it to finish
    # 4. stop it again and remove its registration from the VM
    scripts/secrets.py run /forgejo-runner/connections /forgejo-runner/registry -- make ci-runner-configure CI_RUNNER_CONFIGURE_APPROVED=yes
    ssh debian@192.168.0.33 'systemctl is-active forgejo-runner-publish; test ! -e /etc/forgejo-runner/publish.yml && echo removed'
    ```

    The role restarts only the instance whose configuration changed: turning publication on or off starts or stops
    `forgejo-runner-publish` and leaves `forgejo-runner` (main) and its jobs alone. Turning it off removes
    `publish.yml` right after stopping the service, before any restart of main, so a restart that fails cannot leave
    the publish registration on the VM; a configure that fails between writing a configuration and restarting its
    instance leaves `/etc/forgejo-runner/.restart-<instance>`, and the next configure restarts it although nothing
    changed then: after a failed configure, run the next one with ci-runner-01 idle. "Idle" still holds for the first
    toggle after this change is deployed and whenever the binary or the registry login changed, which restart main
    too. Step 2 prints `forgejo-runner-publish` started; the record `ci-runner-01/publish` goes idle in Forgejo. The run's
    log shows the job image by digest, `<version> is not published yet`, `podman build --pull=always --no-cache`, the
    push, `ci_runner_ci_base_image: …:<version>@sha256:…` and the same line read back anonymously; a version the
    registry holds already is refused before anything is built. Step 4 prints `inactive` and `removed`; the record
    goes offline. Then "A new ci-base version" below.

## A new ci-base version (TASK-113, audit A2-03)

The image is built by `publish-ci-base.yml` (step 11; its credential: "Image publication" above), from `node:22-bookworm` by digest, gitleaks checked
against the sha256 `validate.yml` pins, helm (`HELM_VERSION`, checked against `HELM_SHA256` from get.helm.sh's
`.sha256sum` file; the offline tests' chart renderings, TASK-134), Debian's python3 and python3-venv, no Infisical CLI (no workflow of
homelab-iac, the SDKs, the collection or doku-tofu-modules calls it; the Makefile's `infisical` calls run on the
workstation). Before the first new version the lead greps the private repositories, which this clone cannot read:

```sh
for repo in Homelab/cem Homelab/forgejo-custom-theme Homelab/oss-archive doku-code/trame doku-platform/renovate-config; do
  git clone -q --depth 1 "https://git.doku-lab.net/$repo.git" ".local/probe/$repo" &&
  grep -rn infisical ".local/probe/$repo/.forgejo" ".local/probe/$repo/.gitea" ".local/probe/$repo/.github" 2>/dev/null; done
```

Prints nothing when nothing uses it; a hit keeps the CLI out of the image until that workflow installs it itself.
After the publication:

1. `make ci-base-digest CI_BASE_VERSION=<version>` (anonymous) prints `git.doku-lab.net/doku-code/ci-base:<version>@sha256:<digest>`,
   equal to the run's last line. Put it into `ci_runner_ci_base_image` (`configure-ci-runner.yml`), one line, through
   the merge gate. In the same change, once the image carries helm, set `CHART_RENDER_REQUIRED: "1"` in the `env:`
   of validate.yml's job: from then on a missing helm, or a chart that cannot be downloaded, fails the chart tests
   instead of printing SKIPPED (tests/chart_render.py; the merge gate, which has no helm, keeps skipping them). The
   runners then need egress to the chart repositories (the repositories and OCI registries the Argo CD applications
   and the Makefile's chart pins name).
2. Configure ci-runner-02, then ci-runner-01, each while idle (as above). On each, `sudo grep -c '@sha256:' /etc/forgejo-runner/config.yml`
   counts every label, and the first job's log pulls the image by digest.
3. cem's image: `ssh debian@192.168.0.33 "sudo podman image inspect git.doku-lab.net/cem/cem-ci:1.0.3 --format '{{.Digest}}'"`
   gives the digest ci-runner-01 runs; write the label as `…cem-ci:1.0.3@sha256:<digest>` and empty
   `ci_runner_tag_images_accepted`.

Rollback: put the previous line (today `…ci-base:1.0.0@sha256:955bc9c5…`) back and configure again; no tag is ever
pushed twice, so the previous image stays in the registry as it was.

## SDK releases: first setup (TASK-113)

The lead's, in this order. **\[operator\]** marks a step that needs the operator's word.

1. **Revoke the old token \[operator\]**: the token behind `PACKAGE_PUBLISH_USER` / `PACKAGE_PUBLISH_TOKEN` reached every
   CI job of the SDK repositories (Forgejo hands every secret to every non-fork job). Its owner revokes it (user
   settings → Applications), then the lead deletes both secrets wherever they exist (organization doku-automation and
   each SDK repository, Settings → Actions → Secrets). Check, with a token that can read them:

   ```sh
   for scope in orgs/doku-automation repos/doku-automation/doku-secrets-sdk repos/doku-automation/doku-netbox-sdk repos/doku-automation/doku-plane-sdk; do
     curl -sf -H @<(printf 'Authorization: token %s\n' "$FORGEJO_TOKEN") "https://git.doku-lab.net/api/v1/$scope/actions/secrets" |
       jq -r --arg s "$scope" '.[].name | "\($s) \(.)"' || echo "STOP: no answer for $scope"; done | grep PACKAGE_PUBLISH
   ```

   Pass: prints nothing (and no STOP).
2. **Compare the registry with the tags** (anonymous, public reads), to see whether the old token published anything
   it should not have:

   ```sh
   curl -sf "https://git.doku-lab.net/api/v1/packages/doku-automation?limit=50" | jq -r '.[] | "\(.type) \(.name) \(.version)"' | sort
   for r in doku-secrets-sdk doku-netbox-sdk doku-plane-sdk doku-ansible-collection doku-tofu-modules; do
     echo "$r: $(curl -sf "https://git.doku-lab.net/api/v1/repos/doku-automation/$r/tags?limit=50" | jq -r '[.[].name] | sort | join(" ")')"; done
   for p in doku-secrets doku-netbox doku-plane; do
     curl -sf "https://git.doku-lab.net/api/packages/doku-automation/pypi/simple/$p/" | grep -o '[a-z_]*-[0-9.]*[-a-z0-9]*\.\(whl\|tar\.gz\)#sha256=[0-9a-f]*'; done
   ```

   Expected (the audit's A2-06 data, read again on 2026-12-07): exactly `pypi doku-netbox 0.2.0`, `pypi doku-netbox 0.2.1`,
   `pypi doku-plane 0.1.0`, `pypi doku-plane 0.3.0`, `pypi doku-secrets 0.1.0`; tags secrets `v0.1.0`, netbox
   `v0.2.0 v0.2.1`, plane `v0.1.0 v0.3.0`, collection `v0.1.0`, tofu-modules `v1.0.0 v1.1.0 v1.2.0`; the sha256 of
   doku-secrets 0.1.0 and doku-netbox 0.2.1 equal to the hashes in `requirements-doku.txt` (doku-plane 0.3.0's are no
   longer there: its pin left with Plane, TASK-126; compare them with the 2026-12-07 reading instead). Newer tags and
   versions since that day: the [program registry](/docs/architecture/dokulab-program#registry). Any other package,
   version or hash: stop and tell the operator (a version can be deleted and uploaded again).
3. **Tag protection** on each of doku-secrets-sdk and doku-netbox-sdk (Settings → Branches → Protected tags): pattern
   `v*`, allowed users: the operator's account only. doku-plane-sdk is archived since 2026-12-09 (read-only, TASK-126)
   and needs none. Check:

   ```sh
   for r in doku-secrets-sdk doku-netbox-sdk; do
     curl -sf -H @<(printf 'Authorization: token %s\n' "$FORGEJO_TOKEN") "https://git.doku-lab.net/api/v1/repos/doku-automation/$r/tag_protections" |
       jq -c --arg r "$r" '[$r, (.[] | {name_pattern, whitelist_usernames, whitelist_teams})]'; done
   ```

   Pass: each prints `"v*"` with exactly the operator's account and no team.
4. **The new token \[operator\]**: a token with `write:package` only, of the account that publishes (a dedicated one
   is better: the scope covers every package of its owners), stored in Phase as `PACKAGE_UPLOAD_USER` /
   `PACKAGE_UPLOAD_TOKEN` under `/forgejo-packages`, never printed.
5. **Merge the three SDK branches** `fix/trusted-publish` through pull requests in their repositories: `ci` passes,
   including `readme-install` (the README's block against the registry). From then on no workflow of theirs reads a
   secret and `release.yml` uploads nothing.
6. **The upload tool's lock, again whenever the workstation's Python or twine changes**: `requirements-sdk-upload.txt`
   is compiled without environment markers for one Python (3.13 since 2026-12-07, the workstation's; the first copy
   came from doku-secrets-sdk for 3.11); `make sdk-release-upload` refuses a `python3` whose minor version is not the
   one the lock's header names. On the workstation, in a throwaway directory:

   ```sh
   d="$(mktemp -d)"; v="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
   echo twine==7.0.0 | uv pip compile --generate-hashes --python-version "$v" \
     --python-platform x86_64-unknown-linux-gnu - -o "$d/lock.txt"
   diff <(grep -E '^[a-z0-9]' requirements-sdk-upload.txt) <(grep -E '^[a-z0-9]' "$d/lock.txt")
   python3 -m venv "$d/venv" && "$d/venv/bin/pip" install --isolated --require-hashes --only-binary :all: --no-deps -r "$d/lock.txt" \
     && "$d/venv/bin/twine" --version
   ```

   Read the diff (names and versions). Confirm each name against the `requires_dist` of the pinned parent its `# via`
   line names on pypi.org (`https://pypi.org/pypi/<parent>/<version>/json`), in particular `lazy-importer==0.1.0`
   (via importlib-metadata), which the review could not confirm: a name no parent requires is a substitution, stop.
   `twine --version` prints 7.0.0. Then replace `requirements-sdk-upload.txt` with the new lock, keeping its header
   with the new `--python-version`, through the merge gate.
7. **The first release through the new path** ("An SDK release"), then record the evidence in TASK-113, including
   whether an anonymous client could download the artifact (step 2 of "An SDK release").

## An SDK release

1. The operator merges the version bump (with its CHANGELOG section and README block) and pushes the tag `vX.Y.Z` on
   that commit. `release.yml` runs on the pool: its summary lists both sha256 and the upload command. It keeps the
   artifact one day; after that, re-run the job.
2. The lead reads the tag's diff since the previous release, then plans (anonymous, no credential):
   `make sdk-release-upload SDK=<repository> TAG=vX.Y.Z`. Expected: `commit <sha> on the default branch; run <id> …
   succeeded`, the two `<sha256>  <file>` lines equal to the run's summary, `… both files equal to the tagged
   source`, `plan: would upload …`. A refusal names what differs; nothing was uploaded. An HTTP 401 or 403 on
   `…/zip` means artifacts need a reader's token: stop, that is the open fallback in "SDK releases".
3. Upload: `scripts/secrets.py run /forgejo-packages -- make sdk-release-upload SDK=<repository> TAG=vX.Y.Z SDK_RELEASE_UPLOAD_APPROVED=yes`.
   It repeats step 2, installs twine into `.local/sdk-upload-venv` from `requirements-sdk-upload.txt`, uploads, and
   ends with `uploaded and read back: <package> <version>, both files with the checked sha256`.
4. Update homelab-iac's `requirements-doku.txt` and the SDK's README block to the new version and both sha256.

Rollback: before step 3 nothing changed. An uploaded version cannot be replaced: a bad one is fixed by the next patch
version; deleting it from the registry is the operator's decision.

When step 3 fails after the upload started (twine fails after the wheel was accepted, the read-back refuses, the
registry answers 409), the registry may hold part of the version or other bytes, and every later run refuses it as
"already holds". Read the simple page
(`curl -sf https://git.doku-lab.net/api/packages/doku-automation/pypi/simple/<package>/`) and compare its files and
sha256 with the plan's two lines. A missing file or a differing sha256: stop; the operator deletes that version
(package page → Settings → Delete, or `DELETE /api/v1/packages/doku-automation/pypi/<package>/<version>`), then run step 3
again. Both files present with the plan's sha256: the upload succeeded and only the read-back failed; record it. Never
upload different bytes under a version number once a consumer may have pinned it (its hashes would then refuse it, or
worse, a fresh install would differ from a pinned one): bump the patch version instead.

## Rebuild a runner

A runner is cattle: its configuration is in Git, its registrations in Phase, its caches are caches.

1. Stop it from taking jobs: `ssh debian@<ip> sudo systemctl stop forgejo-runner` (running jobs get 10 minutes).
2. Recreate the VM through its root (a pool runner: `terraform/stacks/ci-runner-pool`, whose module refuses to
   destroy; a replacement is a reviewed plan with the operator's approval, AGENTS.md "Safety"). The registrations
   stay valid: the same UUID/token pairs are written again by the configure target.
3. `make ci-runner-pool-hostkeys` (or `ci-runner-hostkeys`), then the configure target. The first job on the new VM
   pulls `ci-base` (1.37 GB) again.

A registration that leaked or was lost: delete the runner record in Forgejo, create a new one (step 3 above), store
it under the same names, configure again.

## Add capacity

- **More slots on a runner**: raise its memory (and vCPU) in its private `terraform.tfvars`, run the preflight with
  the new size, plan (the pool's plan runs the preflight itself) and apply an in-place update only; it applies at
  the next reboot; reboot when idle and run the configure target: the slot formula reads the new size.
- **Another runner**: the CI block has no free slot (VM 305 and `.35`, which ADR-025 named for a later `ci-runner-03`,
  are the merge gate's validation guest since TASK-118: [validation guest](/docs/guides/validation-guest)). A new pool runner
  needs a new address block first (ADR-025 and the NetBox ranges), then: reserve it in NetBox, add an entry to
  `runners` in `terraform/stacks/ci-runner-pool/terraform.tfvars` (and widen the root's name and VMID validation), add
  it to the `hosts` of the public registrations in `configure-ci-runner.yml`, to `CI_RUNNER_POOL_SECRETS` in the
  Makefile, to `instances` of `runners` in `services/homepage/metrics/sources.json` and to the `ci_runners` targets in
  `services/observability/infrastructure.alloy`; create its registrations under `/forgejo-runner/<name>`; preflight,
  plan, apply, host keys, configure.
- **Maintenance on the pool runner's node**: stop the runner first (`ssh debian@192.168.0.34 sudo systemctl stop
  forgejo-runner`, then shut the VM down). Public repositories wait until it is back; ci-runner-01 does not take them
  (ADR-025).

## Clean-up and limits

`ci-runner-prune.timer` (nightly, 04:17 + up to 15 min) runs `/usr/local/sbin/ci-runner-prune`. It does nothing while
`forgejo-runner-publish` is active. Otherwise it keeps the images of the runner's labels, on ci-runner-01 the
publication base image (by digest) and the work caches of the runner's registrations (`oss-archive-cache` on
ci-runner-01), and removes stale job containers, every other image and volumes no container uses that are older than
a day. Do not restart `nftables.service` on a runner: Debian's `/etc/nftables.conf` begins with `flush ruleset`,
which removes Podman's network rules while jobs run; the exporter's table is loaded on its own.

## CI metrics (TASK-112)

`scripts/ci-collector.py` reads the Actions runs of the repositories in
`services/forgejo/ci-collector/repositories.yaml` (homelab-iac and the seven engineering repositories) and the merge
gate's reports in `.local/merge-gate`, and pushes them to VictoriaMetrics. Grafana's dashboard **CI** shows run queue
time, run and job durations, failure rate, the runners' queues and the gate's steps. vmalert (group `automation`,
warnings): `CiCollectorNotRunning` when the collector has not pushed for 30 minutes, or never has in seven days;
`CiRepositoryUnreadable` when no push of the last hour could read a listed repository; `CiMainValidateFailed` while the
newest finished `validate.yml` run of homelab-iac (main only) failed, cancelled runs not counted, until a run succeeds
(#798: it was red for days while the merge gate was green); the regression warnings below.

- **What it reads.** GET only; anonymous for a public repository. A private one needs a read-only token
  (`read:repository`) as `CI_COLLECTOR_TOKEN` in `.local/ci-collector.env` (mode 0600, written by the operator;
  `make ci-collector-install` refuses another mode). The token goes to `git.doku-lab.net` only, never on a redirect
  to another host or to http (refused), and is never printed. The runs list, a run, a run's jobs and the tasks list:
  [Forgejo Actions runs, jobs and tasks](/docs/reference/external/forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric).
- **What it writes.** One sample per finished run, stamped at its end: duration (when it started) and a `1` for its
  conclusion; its queue time (creation to start) at its start, for a first attempt only. One per finished job: a `1`
  for its conclusion and, from its task (a job carries no times on Forgejo 17; `task_id` joins it to the task),
  its duration `updated_at - run_started_at`, only for a finished task in the job's status that lies inside the run's
  start and end. A job's queue time is not written: Forgejo does not say when a job began to wait. Now: the jobs
  running and waiting per runner label (`blocked` jobs wait on their needs, not on a runner, and do not count), for
  the listed repositories only: another repository's jobs on a shared label are not seen. Each step of each new gate
  report. Labels: repository, workflow file, job name, runner label, conclusion, never a commit, run number or branch
  (a value that looks like one is masked; a short one, such as a run number under 1000 inside a job name, is not).
  Why samples rather than a histogram: `quantile_over_time` and `count_over_time` give exact percentiles, counts and
  failure rates over any window, from fewer series and without cumulative counters to rebuild after the state is
  lost. `.local/ci-collector/report.json` holds the last run's outcome per repository (`missing` for a 404, `error`,
  runs counted, re-runs, runs left for the next pass, unknown status words, runs abandoned, job times missing or
  dropped). The report, the state and the baseline are written whole through a private temporary name, mode 0600
  (`scripts/local_state.py`): their one reader is the account that runs the collector (the operator's user timer,
  `make ci-collector`); the metrics leave by the push, nothing reads or scrapes these files.
- **State and progress.** `.local/ci-collector/state.json`: per repository the highest run id processed, the runs in
  progress and the end time of the recent runs counted, and the last gate report read. It advances only after
  VictoriaMetrics accepted the push, so a failed push is retried whole. At most `runs_per_pass` (35) runs per
  repository are counted in one invocation, oldest first, and the state moves to the highest id counted: at most
  20 runs pages, 35 jobs requests and 20 tasks pages per repository, 8 x 75 = 600 requests, 300 s at a pessimistic
  0.5 s each, inside the unit's 10-minute timeout. The first collection reads up to the newest 1000 runs and works
  them off over several timer runs: the 844 runs of homelab-iac on 2026-12-07 take 25 passes, about two hours. A
  run whose status is not a finished one stays pending (an unknown status word is counted in the report) and leaves
  the list a week after its creation; a run still waiting for a runner after a week leaves it too, and no longer
  counts in the waiting gauge. One invocation at a time: a second one, `make ci-collector` during a timer run
  for one, exits 0 with one line.
- **Re-runs.** Forgejo re-runs a run under the same id; the collector counts it again when it ends at a new time,
  without a queue sample (its creation is the first attempt's). Two limits: a re-run of a run older than the pages
  read in that pass (usually only the newest page) is not noticed; and the re-run semantics are not verified live,
  because no re-run existed to read on 2026-12-07. A re-run of a run whose end the state no longer holds (more than
  300 runs later) and that is first seen in progress is counted as a first attempt, with a queue sample from the first
  attempt's creation.
- **Late samples.** A sample is pushed after its own time: a run's queue sample at its start, minutes before the run
  ends; a run up to the timer's 5 minutes after its end; a backlog days later. VictoriaMetrics caches range-query
  results for windows older than `-search.cacheTimestampOffset` (5 minutes by default), so an open board can miss
  late samples until its cache entry goes. `reset_rollup_cache: true` in `repositories.yaml` makes the collector
  reset that cache once after each accepted push (`/internal/resetRollupResultCache`, best effort, never failing the
  run); it is off until the endpoint is verified live on the single-node VictoriaMetrics.
- **Duplicates.** What the code guarantees: a sample is pushed again only after a crash, or a push VictoriaMetrics
  accepted but answered too late, between the push and the state write (the state then does not advance and the
  next timer run pushes the same runs, same timestamps, same values); deleting the state re-reads runs. Nothing
  else repeats a sample. VictoriaMetrics runs without `-dedup.minScrapeInterval` (read 2026-12-07); its
  documentation says it then keeps every ingested sample, so such a repeat is stored twice (not read live). Effect:
  `count_over_time` counts that pass twice (the failure-rate and runs-per-day panels; the regression warnings'
  minimum of 5 and 10 runs is reached sooner); a median weighs the repeated runs twice, a small shift since a pass
  repeats whole. Live read: `/api/v1/export?match[]=homelab_ci_gate_step_seconds{job="<a step>"}` lists the stored
  timestamps (a repeat shows the same timestamp twice); `count_over_time(homelab_ci_gate_step_seconds{job="<a step>"}[7d])`
  against the reports in `.local/merge-gate`. The fix, `-dedup.minScrapeInterval=1ms` (identical timestamps kept
  once), restarts the database: a separate change of the observability role, not made.
- **The rollup cache after a backfill.** What the code guarantees: samples arrive late (a queue sample minutes
  after its time, a run up to 5 minutes after its end, the first collection a day of gate reports at once) and the
  collector resets the cache only with `reset_rollup_cache: true` (off). What depends on it: the board's range
  queries (they may miss late samples until their cache entry goes) and, if VictoriaMetrics' instant-query cache
  for long windows applies to `count_over_time` (`-search.minWindowForInstantRollupOptimization`, 3 h by default,
  per its documentation, not read live), the warnings' run counts: a missed late sample makes a count lower, so a
  warning starts later, never earlier. The medians and the thresholds do not depend on it. Live read: the flag's
  value in `http://<victoria-metrics>:8428/flags` (it needs the host's key, [alerts](/docs/guides/alerts)), and the same `count_over_time(...[14d] offset 1d)` with and
  without `&nocache=1` on `/api/v1/query`: equal means nothing to reset.
- **Running it.** `make ci-collector` (once; `CI_COLLECTOR_METRICS_URL=off` writes the report and leaves the state),
  `make ci-collector-install CI_COLLECTOR_INSTALL_APPROVED=yes` on the orchestration host (user timer, every 5 minutes;
  [what it needs and writes there](/docs/guides/agent-compute#user-timers);
  `journalctl --user -u ci-collector`). The unit has no sandboxing options: user units cannot set up namespaces on
  this machine (`apparmor_restrict_unprivileged_userns=1`).
- **Baseline.** `make ci-collector-baseline` prints, per repository and workflow (and job, from its task's times),
  the median and p90 of the 20 successful runs before the latest (nearest rank), from the state file only. A line is
  a warning when the latest is both 20 % and 30 s above the median, the merge gate report's thresholds. Its exit
  status is always 0; `--runs` below 1 is a usage error.
- **Regression warnings.** `CiGateStepSlower` (per gate step), `CiWorkflowSlower` (per workflow's successful runs)
  and `CiQueueSlower` (per workflow's queue time, first attempts), in `services/observability/alerts.yml`: warnings,
  never a gate or a failing check. Each compares the median of the last day with the median of the 14 days before it
  (`quantile_over_time(0.5, …[1d])` against `…[14d] offset 1d`: one sample per run at an irregular time is read only
  by a window function; an instant query finds a sample only within the 5-minute staleness interval after a run).
  It fires when the last day is both 1.5 times (twice for the queue) and 60 s (gate step) or 120 s (run, queue)
  above, with at least 5 runs in the day and 10 in the baseline, successful runs only, held for 6 hours: one slow run
  moves neither median. A firing warning stays firing for 60 hours after its condition stops (`keep_firing_for`): a
  quiet weekend (under 5 runs in a day, about 50 hours) neither resolves it nor restarts its clock; a regression that
  ends resolves 60 hours later; a quiet stretch over 60 hours resets it. The reasons for each number are beside the
  rules. A new or renamed step or workflow has no baseline and no warning until 10 successful runs lie in the 14 days
  before the last day. The dashboard's row **Regressions** shows both windows; its table lists the most regressed
  gate step first. Alertmanager sends one message per rule and repeats it once a day.
  - *Limits.* A lasting regression becomes the baseline after about a week (once regressed runs are half the
    window) and the warning then resolves by itself; a gradual one (a few percent a day) never fires, since the
    baseline follows it. The main confounder is load: gate steps are timed on the workstation, whatever runs beside
    them, and a whole day of heavy parallel work (several workers, an integration as `claude-gate`) can lift many
    steps at once. A load warning names many unrelated steps at once (one message listing them) and fades when the
    gate runs on a quiet stretch; a code regression names one step or a few related ones, starts with a merge that
    touched them, and stays. The workstation has no metrics agent (`OBS_AGENT_ROOTS`), so no panel shows its load:
    the day's worker sessions (`scripts/agent-worker.sh list`) and its journal say what ran beside the gate.
  - *Work package.* The lead's manual act until the backlog is in OpenProject (the lead's decision, recorded in
    TASK-112): a warning firing for 3 days (gaps of a quiet weekend included, see above) becomes one work package per
    alert name and step or workflow (search it first; the alert's labels are its title), linking the dashboard row.
    The window to act is therefore roughly days 3 to 8, before the baseline absorbs the regression.
