---
id: GUIDE-ci-runners-the-pool-the-publication-process-rebuild-and-capa
title: "CI runners: the pool, the publication process, rebuild and capacity expansion"
summary: How the validation pool and the trusted publication process work, how to deploy, rebuild or add a runner, and how to verify parallel jobs and the socket boundary.
type: guide
status: current
importance: 4
created: 2026-12-05
updated: 2026-12-05
tags: [guide, ci, runner, forgejo]
related: [ADR-024, ADR-008, ADR-014, REF-forgejo-runner-13-0-0-configuration-capacity-timeouts-contai]
source_paths: [ansible/playbooks/configure-ci-runner.yml, ansible/roles/forgejo_runner, terraform/stacks/ci-runner, terraform/stacks/ci-runner-pool, tests/ci-runner.py]
---

# CI runners: the pool, the publication process, rebuild and capacity expansion

The decision and its numbers: [ADR-024](../decisions/ADR-024-ci-execution-architecture-one-validation-label-on-a-general.md).
The runner's configuration keys: [forgejo-runner 13.0.0 reference](../reference/external/forgejo-runner-13-0-0-configuration-capacity-timeouts-contai.md).

## What runs where

| Runner | Root | Process | Labels | Registrations (store) |
|---|---|---|---|---|
| ci-runner-01, VM 303, .33, pve-compute | `terraform/stacks/ci-runner` | `forgejo-runner` (main) | `validation` and the old labels `homelab-iac`, `cem`, `forgejo-theme`, `oss-archive`, `doku-ci`, `doku-platform-ci` | `/forgejo-runner/connections`: `<ENV>_CONNECTION_UUID/_TOKEN` |
| | | `forgejo-runner-publish` | `homelab-publish` (the Podman socket may be mounted) | `/forgejo-runner/connections`: `PUBLISH_HOMELAB_IAC_CONNECTION_UUID/_TOKEN` |
| ci-runner-02, VM 304, .34, pve-lab | `terraform/stacks/ci-runner-pool` | `forgejo-runner` (main) | `validation`, `homelab-iac`, `doku-ci`, `doku-platform-ci` | `/forgejo-runner/ci-runner-02`: `CI_RUNNER_02_<ENV>_CONNECTION_UUID/_TOKEN` |
| deploy-runner-01, VM 302 | `terraform/stacks/deploy-runner` | host mode | `homelab-deploy` | `/deploy-runner` (ADR-014) |

All runners read the registry login from `/forgejo-runner/registry`. Slots: computed per runner from its vCPU and
memory by the playbook (4 vCPU / 6 GiB gives 3, 4 vCPU / 8 GiB gives 4). The playbook (`configure-ci-runner.yml`)
holds which registration lives on which runner (`ci_runner_connections`, key `hosts`).

Workflows: use `runs-on: validation` for anything that only needs `ci-base`. Never mount the socket outside
`homelab-publish`, never use `homelab-publish` from a `pull_request` workflow (`tests/ci-runner.py` checks this
repository's workflows).

## First deployment (TASK-078), in order

Everything below is the lead's: credentials, Forgejo, Proxmox and NetBox writes.

1. **Before merging, check the other repositories** (read-only): no workflow outside homelab-iac may still mount
   the socket, because the validation process stops offering it.

   ```sh
   for repo in <every repository of doku-automation, doku-platform, cem, forgejo-custom-theme, oss-archive>; do
     git clone -q --depth 1 "https://git.doku-lab.net/$repo.git" ".local/probe/$repo" &&
     grep -rnE 'podman\.sock|docker\.sock' ".local/probe/$repo/.forgejo" ".local/probe/$repo/.github" 2>/dev/null; done
   ```

   A hit means that workflow needs its own trusted label first (ADR-024); stop and decide.
2. **Fork pull requests**: in Forgejo, confirm that workflows of a fork pull request to homelab-iac need a
   maintainer's approval before they run (or that forks cannot open pull requests there). Without it, do not start
   the publication process (ADR-024, "Pull requests").
3. **NetBox**: reserve VMID 304 and `192.168.0.34/24` for `ci-runner-02` (role CI runner). After the merge,
   `scripts/secrets.py run /netbox -- make netbox-plan` shows the new range 192.168.0.33–.35 and root
   `ci-runner-pool`; apply with `make netbox-apply NETBOX_APPLY_APPROVED=yes`.
4. **Registrations** (as in TASK-049: create, pipe UUID and token into Phase, never print). Name each runner record
   `<host>/<scope>`:

   | Runner | Scope | API | Store path | Names |
   |---|---|---|---|---|
   | ci-runner-01 (publish) | repository `Homelab/homelab-iac` | `POST /repos/Homelab/homelab-iac/actions/runners` | `/forgejo-runner/connections` | `PUBLISH_HOMELAB_IAC_CONNECTION_UUID`, `…_TOKEN` |
   | ci-runner-02 | repository `Homelab/homelab-iac` | `POST /repos/Homelab/homelab-iac/actions/runners` | `/forgejo-runner/ci-runner-02` | `CI_RUNNER_02_HOMELAB_IAC_CONNECTION_UUID`, `…_TOKEN` |
   | ci-runner-02 | organization `doku-automation` | `POST /orgs/doku-automation/actions/runners` | `/forgejo-runner/ci-runner-02` | `CI_RUNNER_02_DOKU_AUTOMATION_CONNECTION_UUID`, `…_TOKEN` |
   | ci-runner-02 | organization `doku-platform` | `POST /orgs/doku-platform/actions/runners` | `/forgejo-runner/ci-runner-02` | `CI_RUNNER_02_DOKU_PLATFORM_CONNECTION_UUID`, `…_TOKEN` |

   The existing six registrations of ci-runner-01 stay; the runner declares the added label `validation` when it
   restarts.
5. **ci-runner-01 memory** (6 → 8 GiB): set `memory = 8192` in the private `terraform/stacks/ci-runner/terraform.tfvars`,
   then `make ci-runner-plan CI_RUNNER_ALLOCATION_REVIEWED=yes MGMT_INPUT_SOURCE=…`. Accept only an in-place update of
   `memory` (no replacement, no change of `proxmox_download_file`); `make ci-runner-apply CI_RUNNER_APPLY_APPROVED=yes
   CI_RUNNER_PLAN_SHA256=…`. Reboot the VM when no job runs (`ssh debian@192.168.0.33 sudo systemctl reboot`); the
   memory applies at that boot. If pve-compute cannot give 2 GiB, skip this step: the runner gets 3 slots at 6 GiB.
6. **Configure ci-runner-01** (now with two processes; the restart lets running jobs finish, up to 10 min):

   ```sh
   scripts/secrets.py run /forgejo-runner/connections /forgejo-runner/registry -- make ci-runner-configure CI_RUNNER_CONFIGURE_APPROVED=yes
   ssh debian@192.168.0.33 'systemctl is-active forgejo-runner forgejo-runner-publish ci-runner-prune.timer; grep -E "capacity|timeout" /etc/forgejo-runner/config.yml'
   ```

   Expected: three `active`, capacity 4 (3 at 6 GiB), `timeout: 1h`. In Forgejo the six old records and
   `ci-runner-01/publish` are idle (online), and the old ones list `validation` among their labels.
7. **ci-runner-02**:

   ```sh
   cp terraform/stacks/ci-runner-pool/terraform.tfvars.example terraform/stacks/ci-runner-pool/terraform.tfvars
   # image_id: the Debian 13 cloud image already on pve-lab (pvesm list local --content import)
   make ci-runner-pool-plan CI_RUNNER_POOL_ALLOCATION_REVIEWED=yes CI_RUNNER_POOL_NEW_STATE=yes MGMT_INPUT_SOURCE=…
   make ci-runner-pool-apply CI_RUNNER_POOL_APPLY_APPROVED=yes CI_RUNNER_POOL_PLAN_SHA256=<printed> MGMT_INPUT_SOURCE=…
   make ci-runner-pool-hostkeys
   scripts/secrets.py run /forgejo-runner/registry /forgejo-runner/ci-runner-02 -- make ci-runner-pool-configure CI_RUNNER_POOL_CONFIGURE_APPROVED=yes
   ```

   The plan creates exactly one `module.runner["ci-runner-02"].proxmox_virtual_environment_vm.this` (VM 304, pve-lab,
   `local-lvm`, 4 cores, 6144 MiB, 48 GB). Expected after configure: capacity 3, three records `ci-runner-02/…` idle.
8. **Monitoring**: the edge write paths admit the runner block now (`ansible/vars/edge.yml`):
   `scripts/secrets.py run /ingress -- make edge-configure EDGE_CONFIGURE_APPROVED=yes`, then
   `scripts/secrets.py run /switch -- make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes` (its inventory now
   reads the ci-runner and ci-runner-pool roots, so step 7 comes first). In Grafana both hosts appear; the Homepage
   card "CI runners" (synced by Argo CD from `main`) says "2 of 2 reporting".
9. **Verify two repositories at once on two runners.** Start two jobs together, then look at both VMs:

   ```sh
   # dispatch Validate in homelab-iac and re-run the latest test run of an organization repository, e.g.
   curl -s -X POST -H "Authorization: token $FORGEJO_TOKEN" -H 'Content-Type: application/json' \
     -d '{"ref":"main"}' https://git.doku-lab.net/api/v1/repos/Homelab/homelab-iac/actions/workflows/validate.yml/dispatches
   # (re-run a doku-automation workflow from its Actions page at the same moment)
   for ip in 192.168.0.33 192.168.0.34; do echo "== $ip"; ssh debian@$ip "sudo podman ps --format '{{.Names}} {{.Image}} {{.RunningFor}}'"; done
   ```

   Pass: each VM shows a job container at the same time, the two belonging to different repositories (the job
   log's first lines also name the runner record, `ci-runner-0N/<scope>`). Record both outputs in TASK-078.
10. **Verify that a validation job cannot mount the socket.** On a throwaway branch `ci-socket-probe` of
    homelab-iac add `.forgejo/workflows/socket-probe.yml`:

    ```yaml
    on: workflow_dispatch
    jobs:
      probe:
        runs-on: validation
        container:
          image: git.doku-lab.net/doku-code/ci-base:1.0.0
          volumes:
            - /run/podman/podman.sock:/var/run/docker.sock
        steps:
          - run: test ! -e /var/run/docker.sock && echo "socket refused"
    ```

    Dispatch it on that branch twice (so both runners are likely to serve it). Pass: the job succeeds, prints
    "socket refused", and its log shows the runner's warning `[/run/podman/podman.sock] is not a valid volume, will
    be ignored`. Delete the branch afterwards. `publish-ci-base.yml` itself is checked by its next dispatch (it now
    runs on `homelab-publish`).

## Rebuild a runner

A runner is cattle: its configuration is in Git, its registrations in Phase, its caches are caches.

1. Stop it from taking jobs: `ssh debian@<ip> sudo systemctl stop forgejo-runner forgejo-runner-publish` (running jobs
   get 10 minutes).
2. Recreate the VM through its root (a pool runner: `terraform/stacks/ci-runner-pool`, whose module refuses to
   destroy; a replacement is a reviewed plan with the operator's approval, AGENTS.md "Safety"). The registrations
   stay valid: the same UUID/token pairs are written again by the configure target.
3. `make ci-runner-pool-hostkeys` (or `ci-runner-hostkeys`), then the configure target, then `make
   observability-agents …`. The first job on the new VM pulls `ci-base` (1.37 GB) again.

A registration that leaked or was lost: delete the runner record in Forgejo, create a new one (step 4 above), store
it under the same names, configure again.

## Add capacity

- **More slots on a runner**: raise its memory (and vCPU) in its private `terraform.tfvars`, plan and apply (an
  in-place update; it applies at the next reboot), reboot when idle, run the configure target: the slot formula reads
  the new size. Check the node's unassigned memory first; pve-lab keeps room for the disposable slots and a held guest.
- **Another runner** (`ci-runner-03`, VM 305, `.35`, the last address of the block): reserve it in NetBox, add an
  entry to `runners` in `terraform/stacks/ci-runner-pool/terraform.tfvars`, add `ci-runner-03` to the `hosts` of the
  registrations it should serve in `configure-ci-runner.yml`, to `CI_RUNNER_POOL_SECRETS` in the Makefile and to
  `instances` of `runners` in `services/homepage/metrics/sources.json`; create its registrations under
  `/forgejo-runner/ci-runner-03` (`CI_RUNNER_03_…`); plan, apply, host keys, configure with both store paths, agents.
  A fourth pool runner needs a new address block first (ADR-024 and the NetBox ranges).
- **Maintenance on pve-lab** (it holds guests of another node): stop ci-runner-02 first
  (`ssh debian@192.168.0.34 sudo systemctl stop forgejo-runner`, then shut the VM down); the pool continues on
  ci-runner-01. Start it again afterwards.

## Clean-up and limits

`ci-runner-prune.timer` (nightly, 04:17 + up to 15 min) runs `/usr/local/sbin/ci-runner-prune`: it keeps the images of
the runner's labels and the named volumes a job may mount (`oss-archive-cache`), and removes stale job containers,
every other image, and volumes no container uses that are older than a day. Every job container is limited to
2 GiB, 2 CPUs and 4096 processes; validation jobs stop after 1 h, publication jobs after 2 h.
