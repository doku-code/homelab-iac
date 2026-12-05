---
id: ADR-025
title: "CI execution architecture: one validation label on a general-purpose runner pool, trusted publication and deployment apart"
summary: "Fork-reachable registrations on pool runners; ci-runner-01 trusted, publication off by default; label validation; slots from size; node chosen by a memory preflight; runners scraped."
type: decision
status: proposed
importance: 4
created: 2026-12-05
updated: 2026-12-05
tags: [decision, ci, runner, security, capacity]
component: execution
related: [ADR-008, ADR-014, ADR-020, ADR-021, ARCH-dokulab-program, GUIDE-ci-runners-the-pool-the-publication-process-rebuild-and-capa, REF-forgejo-runner-13-0-0-configuration-capacity-timeouts-contai, REF-forgejo-17-actions-workflows-of-fork-pull-requests-need-appr]
related_tasks: [TASK-077, TASK-078, TASK-079, TASK-081]
related_milestones: [M024]
supersedes: []
superseded_by: []
---

# ADR-025: CI execution architecture

## Context

Measured by the lead on 2026-12-04 and 2026-12-05 (read-only; Forgejo 17.0.1, forgejo-runner 13.0.0, rootful Podman):

- **One runner process does all CI**: `ci-runner-01` (VM 303 on `pve-compute`, 4 vCPU, 6 GiB, 48 GiB), capacity 2,
  six registrations: repositories homelab-iac, cem, forgejo-custom-theme, oss-archive; organizations doku-automation
  and doku-platform. Its `valid_volumes` list the rootful Podman socket (for `publish-ci-base.yml`) and
  `oss-archive-cache`.
- **Queueing is the bottleneck**: 183 runs in 7 days, 148 created while two others were in flight; each homelab-iac
  push starts three jobs (Validate p50 168 s, p90 191 s, max 297 s). Both nodes are nearly idle on CPU; memory is
  the scarce resource ([baseline](../investigations/ci-cd-baseline-and-runner-topology-2026-12-04.md)).
- **Who can send code**: Homelab/homelab-iac, the five doku-automation repositories and doku-platform/renovate-config
  are public; cem, forgejo-custom-theme and oss-archive are private. Pull requests and Actions are on everywhere,
  forks are not disabled on the instance; no fork or fork pull request exists yet, and whether an outside account can
  reach the instance is not established. Fork pull requests are therefore treated as possible.
- **How a fork pull request reaches a runner**: its runs belong to the base repository, so every registration of
  that repository or its organization may take them, and the pull request's own workflow file chooses `runs-on`.
  The only gate is Forgejo's approval of runs from authors without write access ([Forgejo 17
  reference](../reference/external/forgejo-17-actions-workflows-of-fork-pull-requests-need-appr.md)).
- **What a workflow can ask of the runner** ([forgejo-runner 13.0.0
  reference](../reference/external/forgejo-runner-13-0-0-configuration-capacity-timeouts-contai.md)): binds and named
  volumes whose *source* matches `valid_volumes` (anything else is dropped with a warning), tmpfs, less memory, user,
  hostname, groups. `--mount`, volume options, `--privileged`, capabilities, host namespaces, devices and
  `--cgroup-parent` are dropped. A named volume in `valid_volumes` is shared by every job of the process.
- **Today's gap**: a fork pull request to any of the public repositories could mount the socket on ci-runner-01:
  root on the VM, its registry login, every other job.

## Decision

### Placement by trust

| Runner | Registrations | Process | Labels | Host capability |
|---|---|---|---|---|
| `ci-runner-01` — trusted | cem, forgejo-custom-theme, oss-archive (private Homelab repositories) | `main` | `cem`, `forgejo-theme`, `oss-archive`, `validation` | `oss-archive-cache` only |
| | homelab-iac, publication only | `publish`, **off by default** | `homelab-publish` | the Podman socket |
| pool: `ci-runner-02` (… `ci-runner-03`) | homelab-iac, doku-automation, doku-platform (public: fork pull requests) | `main` | `validation`, `homelab-iac`, `doku-ci`, `doku-platform-ci` | none |
| `deploy-runner-01` | homelab-iac, gated (ADR-014) | host | `homelab-deploy` | the deployment wrapper |

1. **Every registration a fork pull request can reach lives on pool runners**, which hold no publication or
   infrastructure material and offer no host path: `valid_volumes` are the named work caches of the registrations a
   runner holds, none on the pool. The playbook marks each registration `public` and refuses one on a runner that
   holds a publication registration; a registration without the mark is refused too.
2. **ci-runner-01 runs only code the operator's collaborators write**: the private repositories, and publication.
3. **Publication is off by default.** The `publish` process (homelab-iac's repository registration, label
   `homelab-publish`, capacity 1, its own home, no cache server, the only `valid_volumes` entry for the socket) is
   started only for a publication: the lead cancels queued `homelab-publish` jobs (Forgejo gives a new runner the
   oldest pending one), configures with `CI_RUNNER_PUBLISH=enabled`, dispatches, and configures again without it,
   which stops and disables the service and removes its configuration — its registration — from the VM. Turning it
   on permanently is a later decision once the fork pull-request gate is verified live (the guide's step 10).
4. **One general-purpose label, `validation`**, always `ci-base`, on every ci-base registration. The old labels stay
   as aliases until every workflow has moved. Each runner has its own registration per scope; no instance-wide one.
5. **Trusted builds use pinned inputs**: an image a `homelab-publish` job runs or builds from is fully qualified and
   pinned by digest (Renovate refreshes the digest), the build pulls it from the registry (`--pull=always`) and uses
   no cache (`--no-cache`), because ci-runner-01's image storage is shared with its validation jobs.
6. **Deployment stays on `homelab-deploy`** (ADR-014); no CI runner holds an infrastructure or deployment credential
   (ADR-008).

### Options compared for publication

| Option | Publication runs beside | Cost | Result |
|---|---|---|---|
| **a. ci-runner-01 trusted, public registrations on the pool** | private-repository jobs only | none in VMs; public CI loses ci-runner-01's slots until ci-runner-03 | **chosen** |
| b. a dedicated small publish VM | nothing | a VM (2 vCPU, 2 GiB) on a node with little memory to spare, another registration, image and patch cycle | later, if publication becomes frequent or the private repositories become untrusted |
| c. publish stopped by default, started for a dispatch | whatever ci-runner-01 runs | none | **chosen on top of a**: the socket-holding process exists only during a publication the lead watches |
| (round 0) same VM, another process, always on | fork pull-request code | none | rejected: a container escape on the shared kernel reaches the registration and the publication token |

### Residual risk, stated plainly

- **Same kernel**: publication and private-repository jobs run on one VM as rootful containers. A container escape
  by a private repository's job during a publication reaches `REGISTRY_PUBLISH_TOKEN`. Accepted: those repositories
  are written by the operator's collaborators only. Option b removes it.
- **The approval gate**: a fork pull request to homelab-iac can still ask for `homelab-publish` (or `homelab-deploy`)
  in its own workflow file; homelab-iac's repository registrations take it once someone approves the run. Forgejo's
  approval is the only gate, so whoever approves reads the pull request's workflow changes first (the guide's rule).
  With publication off, a request for `homelab-publish` waits in the queue: hence the cancellation before each start.
  If the live check of step 10 fails, publication moves to a private repository.
- **Pool runners run untrusted code by design**: a container escape there reaches the runner's own registrations and
  the registry *read* login, and the LAN (below). Nothing on them publishes or deploys.

### Capacity policy

- **Slots from size**: `min(vCPU, floor((memory GiB × 1024 − 1536) / 1536))`, computed by the playbook from the VM's
  facts (`-e ci_runner_capacity=N` overrides). 4 vCPU / 5 GiB → 2 slots, 6 GiB → 3.
- **Memory**: every job and service container gets `--memory 2g --memory-swap 2g --cpus 2 --pids-limit 4096` and is
  placed in `ci-jobs.slice` (`--cgroup-parent`), whose `MemoryMax` is the VM's memory less 1.5 GiB, without swap; the
  publication build uses the same slice. The per-container limits overlap (slots × 2 GiB exceeds the VM), the slice
  keeps their sum away from the runner, Podman and the exporter; the runner units run with `OOMScoreAdjust=-500`. A
  load run must show the slice's `MemoryPeak` below its `MemoryMax`, no kill outside the slice, no runner restart.
- **Timeouts**: validation 1 h (max observed 297 s), publication 2 h; a restart gives running jobs 10 minutes.
- **Headroom on the pool runner's node, decided by evidence**: a pool runner is placed only where the read-only
  preflight (`scripts/ci-runner-pool-preflight.py`, run by `make ci-runner-pool-plan` on the saved plan and on its own
  by `make ci-runner-pool-preflight`) accepts it: the configured maximum memory of every guest on the node (running
  or stopped), the four disposable slots at 2 GiB if the node is pve-lab, and the planned runner, at most the node's
  memory less a 3 GiB reserve. A refused plan gets no checksum and cannot be applied. By the repository's own examples
  pve-lab (28 GiB; k3s-server-03 6, infra-identity-01 4, pg-02 4, dns-02 1 GiB, slots 8) is refused even at 5 GiB;
  **the lead runs the preflight live and chooses the node from its output**; nothing here assumes pve-lab.

### Numbers (recommended)

| Runner | Node | vCPU | Memory | Slots | Serves |
|---|---|---|---|---|---|
| ci-runner-01 | pve-compute | 4 | 6 GiB (unchanged) | 3 | private repositories; publication when on (+1) |
| ci-runner-02 | where the preflight fits it | 4 | 5 GiB | 2 | public repositories and organizations |
| ci-runner-03 (later) | where the preflight fits it | 4 | 5–6 GiB | 2–3 | as ci-runner-02 |

Public CI keeps two slots on its own VM, no longer shared with private repositories or publication; the next public
slots come from ci-runner-03 (VM 305, .35), not from ci-runner-01.

### Pull requests, public repositories and the network

- Untrusted code — any `pull_request` workflow, any branch of a public repository — runs only on pool labels. Pool
  processes offer no socket, no host path, no privilege; Forgejo gives fork pull requests no secrets.
- A workflow that reads a credential runs on push to a protected ref or on dispatch; it must not restore a cache an
  untrusted ref could have written (the runner's cache server scopes caches by repository, not by ref).
- `homelab-publish` never gets a `pull_request` or `pull_request_target` workflow (`tests/ci-runner.py`).
- **Network**: a job container is masqueraded behind its runner VM's address and reaches the LAN and the internet.
  Jobs need `192.168.0.21:443` (`git.doku-lab.net`), so no cheap L3/L4 rule separates them from the edge's other
  names. **Proposed, not implemented** (a firewall change, operator decision): an nftables rule on the pool runners
  dropping forwarded traffic from container networks to `192.168.0.0/24` except the resolver `.20` (53) and `.21`
  (443).

### Monitoring without a write path

- The runners are **not** among the edge's managed hosts (`ansible/vars/edge.yml`): their job containers would share
  that admission and could push forged series (masking `absent()`-type alerts) or flood Loki. They run no Alloy agent.
- **Implemented**: the observability VM scrapes a node exporter on each runner (`services/observability/infrastructure.alloy`,
  job `ci-runners`, as it scrapes pfSense and the edge); the exporter listens on the runner's LAN address and an
  own nftables table admits `192.168.0.55` only (loaded on its own, never through `/etc/nftables.conf`, whose
  `flush ruleset` would remove Podman's rules). No logs leave the runners; Forgejo Actions metrics and runner logs
  are TASK-081.
- **Proposed** for every agent: a per-agent credential on `/api/v1/write` and `/loki/api/v1/push`, checked by the
  edge. The edge role would hold, from the store, one bearer token per agent host (a Traefik middleware per write
  route admitting only those tokens, `ansible/roles/edge_proxy`); `alloy_agent` would read its own token from the
  store at configure time, write it root-only to the VM and send it in `prometheus.remote_write` and `loki.write`
  `bearer_token_file`. The source-address allow-list stays as a second check. A runner could then push only with a
  token it never holds; until then it does not push at all.

### Cache and image policy (outline; details are TASK-079)

- Job images are pinned by version, pulled once per runner and kept by the nightly clean-up (the images of the
  runner's labels, on ci-runner-01 the publication base image by digest, the work caches of its registrations); it
  removes other images, stale job containers and volumes no container uses, and does nothing while publication runs.
- Each runner process has its own home and therefore its own cache server; publication has none. Caches are per
  runner; a shared cache and prebuilt runtime images are TASK-079's choice.

## Alternatives considered

- **Keep all registrations on ci-runner-01 and add slots there** (8 vCPU, 12 GiB): one VM for all CI, publication
  beside fork pull-request code.
- **One bigger pool runner** (8 vCPU, 10 GiB): no node has that memory to spare by the preflight's rule.
- **Several small pool runners** (2 vCPU / 3 GiB, 1 slot each): each repeats the system, the runner, Podman, a
  1.37 GB image copy and its registrations.
- **Publication on the pool or always on beside public registrations**: rejected above.

## Consequences

- Before ci-runner-01 is reconfigured, ci-runner-02 serves homelab-iac and the organizations; ci-runner-01's
  homelab-iac, doku-automation and doku-platform registrations are then retired (records and store names deleted).
- New registrations: ci-runner-02 for homelab-iac, doku-automation and doku-platform (`/forgejo-runner/ci-runner-02`),
  and the publication registration (`/forgejo-runner/publish`).
- `publish-ci-base.yml` runs on `homelab-publish`. Other repositories need no change on the day; they move to
  `runs-on: validation` at their next change. A workflow elsewhere that mounts the socket stops working (the guide's
  first step looks for one).
- Follow-ups: move homelab-iac's own validation workflows to `validation`; remove the alias labels; ci-runner-03 for
  public capacity; decide the egress rule and the per-agent write credential; option b if the residual becomes
  unacceptable; verify the doku-tofu-modules tag protection (or pin the commit).
