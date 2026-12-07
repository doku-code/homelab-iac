---
title: 'CI runners: the pool, the publication process, rebuild and capacity expansion'
description: Which runner serves whom, how to deploy, rebuild or add a runner, how to run a publication, and how to verify parallel jobs, the volume boundary and the fork pull-request gate.
published: true
tags:
- guide
- current
- ci
- runner
- forgejo
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# CI runners: the pool, the publication process, rebuild and capacity expansion

> **ID:** GUIDE-ci-runners-the-pool-the-publication-process-rebuild-and-capa · **Type:** guide · **Status:** current · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [707d33122173](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/707d33122173f8de8ee5fff159725c7490acb337/docs/guides/ci-runners.md) · `docs/guides/ci-runners.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/ci-runners.md)
>
> **Related:** [ADR-025: CI execution architecture](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [ADR-014: Dedicated Forgejo deployment runner](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner) · [forgejo-runner 13.0.0 configuration: capacity, timeouts, container options and limits, valid volumes, cache](/docs/reference/external/forgejo-runner-13-0-0-configuration-capacity-timeouts-contai) · [Forgejo 17 Actions: workflows of fork pull requests need approval](/docs/reference/external/forgejo-17-actions-workflows-of-fork-pull-requests-need-appr)

The decision and its numbers: [ADR-025](/docs/decisions/adr-025-ci-execution-architecture-one-validation-label-on-a-general).
The runner's configuration keys and what a workflow can and cannot set:
[forgejo-runner 13.0.0 reference](/docs/reference/external/forgejo-runner-13-0-0-configuration-capacity-timeouts-contai).
The fork pull-request gate: [Forgejo 17 reference](/docs/reference/external/forgejo-17-actions-workflows-of-fork-pull-requests-need-appr).

## What runs where

| Runner | Root | Process | Labels | Registrations (store) |
|---|---|---|---|---|
| ci-runner-01, VM 303, .33, pve-compute — **trusted** | `terraform/stacks/ci-runner` | `forgejo-runner` (main) | `cem`, `forgejo-theme`, `oss-archive`, `validation` (private repositories only) | `/forgejo-runner/connections`: `CEM_…`, `CUSTOM_THEME_…`, `OSS_ARCHIVE_CONNECTION_UUID/_TOKEN` |
| | | `forgejo-runner-publish`, **off by default** | `homelab-publish` (the Podman socket may be mounted) | `/forgejo-runner/publish`: `PUBLISH_HOMELAB_IAC_CONNECTION_UUID/_TOKEN` |
| ci-runner-02, VM 304, .34 — **pool** | `terraform/stacks/ci-runner-pool` | `forgejo-runner` (main) | `validation`, `homelab-iac`, `doku-ci`, `doku-platform-ci` (public repositories, fork pull requests) | `/forgejo-runner/ci-runner-02`: `CI_RUNNER_02_<ENV>_CONNECTION_UUID/_TOKEN` |
| deploy-runner-01, VM 302 | `terraform/stacks/deploy-runner` | host mode | `homelab-deploy` | `/deploy-runner` (ADR-014) |

All runners read the registry login from `/forgejo-runner/registry`. Slots are computed per runner from its vCPU and
memory (4 vCPU / 5 GiB gives 2, 6 GiB gives 3). Which registration lives where is `ci_runner_connections` in
`configure-ci-runner.yml` (`hosts`, `public`); the playbook refuses a public registration on a runner that holds the
publication registration. Every job container runs in `ci-jobs.slice` (all jobs together at most the VM's memory
less 1.5 GiB) with 2 GiB, 2 CPUs and 4096 processes each; validation jobs stop after 1 h, publication after 2 h.

Workflows: `runs-on: validation` for anything that only needs `ci-base`. Never mount the socket outside
`homelab-publish`; never use `homelab-publish` from a `pull_request` or `pull_request_target` workflow; an image a
`homelab-publish` job runs or builds from is fully qualified and pinned by digest (`tests/ci-runner.py`).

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
   `scripts/secrets.py run /netbox -- make netbox-plan` lists the range 192.168.0.33–.35 and root `ci-runner-pool`
   as additions and nothing else; then `make netbox-apply NETBOX_APPLY_APPROVED=yes`.
3. **Registrations** (as in TASK-049: create, pipe UUID and token into Phase, never print). Name each runner record
   `<host>/<scope>`:

   | Runner | Scope | API | Store path | Names |
   |---|---|---|---|---|
   | ci-runner-02 | repository `Homelab/homelab-iac` | `POST /repos/Homelab/homelab-iac/actions/runners` | `/forgejo-runner/ci-runner-02` | `CI_RUNNER_02_HOMELAB_IAC_CONNECTION_UUID`, `…_TOKEN` |
   | ci-runner-02 | organization `doku-automation` | `POST /orgs/doku-automation/actions/runners` | `/forgejo-runner/ci-runner-02` | `CI_RUNNER_02_DOKU_AUTOMATION_CONNECTION_UUID`, `…_TOKEN` |
   | ci-runner-02 | organization `doku-platform` | `POST /orgs/doku-platform/actions/runners` | `/forgejo-runner/ci-runner-02` | `CI_RUNNER_02_DOKU_PLATFORM_CONNECTION_UUID`, `…_TOKEN` |
   | ci-runner-01 (publish) | repository `Homelab/homelab-iac` | `POST /repos/Homelab/homelab-iac/actions/runners` | `/forgejo-runner/publish` | `PUBLISH_HOMELAB_IAC_CONNECTION_UUID`, `…_TOKEN` (needed only at step 10) |

   ci-runner-01 keeps its cem, forgejo-custom-theme and oss-archive registrations. Its homelab-iac, doku-automation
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
   for scope in repos/Homelab/cem repos/Homelab/forgejo-custom-theme repos/Homelab/oss-archive; do
     curl -sf -H "Authorization: token $FORGEJO_TOKEN" "https://git.doku-lab.net/api/v1/$scope" | jq -r '"\(.full_name) private=\(.private)"' || echo "MISSING $scope"
   done
   curl -sf -H "Authorization: token $FORGEJO_TOKEN" https://git.doku-lab.net/api/v1/orgs/Homelab | jq -r '"Homelab visibility=\(.visibility)"'
   ```

   Pass: three `private=true` lines and `visibility=private` (or `public` with private repositories), recorded in
   TASK-078. With the egress rule on, `sudo nft list table inet ci_runner_egress` shows the three accepts and the
   drop on ci-runner-02, and `sudo nft list tables` on ci-runner-01 lists no `ci_runner_egress`. In Forgejo the three records
   `ci-runner-02/…` are idle. homelab-iac and the organizations are now served by both ci-runner-01 (old
   configuration) and ci-runner-02.
6. **Monitoring by scrape**: the observability VM reads the runners' node exporters (`infrastructure.alloy`); the
   runners push nothing and are not among the edge's managed hosts.

   ```sh
   scripts/secrets.py run /switch /garage -- make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes OBS_ANSIBLE_ARGS='--limit infra-observability-01'
   ssh debian@192.168.0.55 'curl -s -o /dev/null -w "%{http_code}\n" http://192.168.0.34:9100/metrics'   # 200
   ssh debian@192.168.0.34 'curl -s -m 3 http://192.168.0.34:9100/metrics >/dev/null; echo $?'           # 28: refused from anywhere else
   ```

   ci-runner-01's exporter answers after step 7: until then its target in the `ci-runners` job is down (`up == 0`)
   and the card says "1 of 2 reporting"; that is expected. In Grafana `node_load1{instance=~"ci-runner-0[12]"}` returns both
   once step 7 is done; the Homepage card "CI runners" then says "2 of 2 reporting".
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
    curl -sf -H "Authorization: token $FORGEJO_TOKEN" "$api/runners/jobs?labels=homelab-publish" > .local/publish-jobs.json \
      && jq -e 'type == "array"' .local/publish-jobs.json >/dev/null \
      && jq -r '.[] | "\(.run_id) \(.id) \(.name) \(.status)"' .local/publish-jobs.json \
      || echo "STOP: no valid answer from Forgejo"
    #    a "running" line is a publication in progress: never cancel it; stop here and wait until it is gone.
    #    cancel only the runs whose status is "waiting", then list again:
    #    curl -sf -X POST -H "Authorization: token $FORGEJO_TOKEN" "$api/runs/<run_id>/cancel"   # 204
    #    go on only when the list printed nothing and no STOP
    # 2. start the process (idle ci-runner-01 only, see below)
    scripts/secrets.py run /forgejo-runner/connections /forgejo-runner/publish /forgejo-runner/registry -- \
      make ci-runner-configure CI_RUNNER_CONFIGURE_APPROVED=yes CI_RUNNER_PUBLISH=enabled
    # 3. dispatch publish-ci-base.yml on main once, wait for it to finish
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
    log shows the job image by digest, `podman build --pull=always --no-cache`, and a push of `ci-base:1.0.0`. Step 4
    prints `inactive` and `removed`; the record goes offline.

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
- **Another runner** (`ci-runner-03`, VM 305, `.35`, the last address of the block): reserve it in NetBox, add an
  entry to `runners` in `terraform/stacks/ci-runner-pool/terraform.tfvars`, add `ci-runner-03` to the `hosts` of the
  public registrations in `configure-ci-runner.yml`, to `CI_RUNNER_POOL_SECRETS` in the Makefile, to `instances` of
  `runners` in `services/homepage/metrics/sources.json` and to the `ci_runners` targets in
  `services/observability/infrastructure.alloy`; create its registrations under `/forgejo-runner/ci-runner-03`
  (`CI_RUNNER_03_…`); preflight, plan, apply, host keys, configure. A fourth pool runner needs a new address block
  first (ADR-025 and the NetBox ranges).
- **Maintenance on the pool runner's node**: stop the runner first (`ssh debian@192.168.0.34 sudo systemctl stop
  forgejo-runner`, then shut the VM down). Public repositories wait until it is back unless ci-runner-03 exists;
  ci-runner-01 does not take them (ADR-025).

## Clean-up and limits

`ci-runner-prune.timer` (nightly, 04:17 + up to 15 min) runs `/usr/local/sbin/ci-runner-prune`. It does nothing while
`forgejo-runner-publish` is active. Otherwise it keeps the images of the runner's labels, on ci-runner-01 the
publication base image (by digest) and the work caches of the runner's registrations (`oss-archive-cache` on
ci-runner-01), and removes stale job containers, every other image and volumes no container uses that are older than
a day. Do not restart `nftables.service` on a runner: Debian's `/etc/nftables.conf` begins with `flush ruleset`,
which removes Podman's network rules while jobs run; the exporter's table is loaded on its own.
