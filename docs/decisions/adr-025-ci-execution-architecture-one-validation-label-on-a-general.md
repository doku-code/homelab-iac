---
title: 'ADR-025: CI execution architecture'
description: Fork-reachable registrations on pool runners; ci-runner-01 trusted, publication off by default; label validation; node by memory preflight; egress rule an open decision.
published: true
tags:
- decision
- proposed
- ci
- runner
- security
- capacity
editor: markdown
date: '2026-12-07T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# ADR-025: CI execution architecture

> **ID:** ADR-025 · **Type:** decision · **Status:** proposed · **Updated:** 2026-12-07 · **Source:** Homelab/homelab-iac · commit [10de1e903f33](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/10de1e903f33e58f2e87674d28c6b091ff42e54d/docs/decisions/ADR-025-ci-execution-architecture-one-validation-label-on-a-general.md) · `docs/decisions/ADR-025-ci-execution-architecture-one-validation-label-on-a-general.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-025-ci-execution-architecture-one-validation-label-on-a-general.md)
>
> **Related:** [ADR-028 — Package and image publication credentials live in Phase and are used from the workstation](/docs/decisions/adr-028-package-and-image-publication-credentials-live-in-phase-and) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [ADR-014: Dedicated Forgejo deployment runner](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [DokuLab engineering program](/docs/architecture/dokulab-program) · [CI runners: the pool, the publication process, rebuild and capacity expansion](/docs/guides/ci-runners) · [forgejo-runner 13.0.0 configuration: capacity, timeouts, container options and limits, valid volumes, cache](/docs/reference/external/forgejo-runner-13-0-0-configuration-capacity-timeouts-contai) · [Forgejo 17 Actions: workflows of fork pull requests need approval](/docs/reference/external/forgejo-17-actions-workflows-of-fork-pull-requests-need-appr) · [TASK-077 — CI baseline and execution architecture: runner topology, measured bottlenecks, pool and trust-boundary decision](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-077-ci-baseline-and-execution-architecture-runner-topology-measu.md) · [TASK-078 — General-purpose runner pool: ci-runner-02 on pve-lab through IaC, shared label, tuned capacity on ci-runner-01](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-078-general-purpose-runner-pool-ci-runner-02-on-pve-lab-through.md) · [TASK-079 — CI runtime images and caching: prebuilt, digest-pinned tools instead of per-run installation](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-079-ci-runtime-images-and-caching-prebuilt-digest-pinned-tools-i.md) · [TASK-081 — Runner observability: host metrics, Forgejo Actions queue and duration metrics, dashboard and alerts](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-081-runner-observability-host-metrics-forgejo-actions-queue-and.md) · [TASK-113 — Publication trust and supply chain: SDK releases on a trusted runner, CI image rebuilt and pinned by digest, safe install instructions, wiki readers not administrators](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-113-publication-trust-and-supply-chain-sdk-releases-on-a-trusted.md) · [M024 — CI/CD performance: runner pool, runtime images, caching, workflow architecture and observability](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M024-ci-cd-performance-runner-pool-runtime-images-caching-workflo.md)

## Context

Measured by the lead on 2026-12-04 and 2026-12-05 (read-only; Forgejo 17.0.1, forgejo-runner 13.0.0, rootful Podman):

- **One runner process does all CI**: `ci-runner-01` (VM 303 on `pve-compute`, 4 vCPU, 6 GiB, 48 GiB), capacity 2,
  six registrations: repositories homelab-iac, cem, forgejo-custom-theme, oss-archive; organizations doku-automation
  and doku-platform. Its `valid_volumes` list the rootful Podman socket (for `publish-ci-base.yml`) and
  `oss-archive-cache`.
- **Queueing is the bottleneck**: 183 runs in 7 days, 148 created while two others were in flight; each homelab-iac
  push starts three jobs (Validate p50 168 s, p90 191 s, max 297 s). Both nodes are nearly idle on CPU; memory is
  the scarce resource ([baseline](/docs/investigations/ci-cd-baseline-and-runner-topology-2026-12-04)).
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
   holds a publication registration; a registration without the mark is refused too. At every configure it reads
   each registration's repository or organization anonymously from Forgejo (200: public, 404: hidden; no `.netrc`,
   no basic authentication) and refuses a mark that disagrees, so a repository made public later cannot stay on
   ci-runner-01 unnoticed. Its limit: it catches only a `public: false` registration that is public. A 404 also
   answers a typo or stale `scope`, and a repository of a `limited` organization, hidden from anonymous clients but
   visible to and forkable by any signed-in account; neither is caught. The lead covers them with an authenticated
   existence and visibility check of the private scopes (the guide's step 5), once and after any scope or visibility
   change.
2. **ci-runner-01 runs only code the operator's collaborators write**: the private repositories, and publication.
3. **Publication is off by default.** The `publish` process (homelab-iac's repository registration, label
   `homelab-publish`, capacity 1, its own home, no cache server, the only `valid_volumes` entry for the socket) is
   started only for a publication: the lead cancels queued `homelab-publish` jobs (Forgejo gives a new runner the
   oldest pending one), configures with `CI_RUNNER_PUBLISH=enabled`, dispatches, and configures again without it,
   which stops and disables the service and removes its configuration — its registration — from the VM, directly
   after stopping it and before any other instance is restarted, so a failed restart cannot leave it behind. The role
   restarts only an instance whose own configuration or unit changed, so the toggle leaves the `main` process and its
   jobs alone; the decision is kept in a marker per instance until the restart succeeded, so a run that fails in
   between still restarts it on the next run. Turning it on permanently is a later decision once the fork pull-request gate is verified live (the
   guide's step 10).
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
- **Pool runners run untrusted code beside trusted jobs**: the label `homelab-iac` is served only by the pool once
  ci-runner-01's homelab-iac registration is retired, and it carries homelab-iac's own main-only workflows:
  `validate.yml`, `harness-docs-validate.yml` and `harness-wiki-publish.yml`, which passes `forgejo.token` with write
  access to the repository and its wiki. The organizations' release or publication workflows, if any, run there too
  (the guide's step 1 lists them). They run on the same VM and the same rootful Podman as approved fork pull
  requests: a container escape from a fork pull request's job could take the token of a main job running at the same
  time, the runner's registrations and the registry *read* login, and reach the LAN (below). This is not worse than
  today, where all of it shares ci-runner-01 with the socket.
- **Operator decision, not implemented: a trusted label for public repositories' main-only jobs.** homelab-iac's
  main-only workflows (and an organization's release workflows) could move to a label served only by ci-runner-01,
  e.g. `homelab-trusted`, registered like `homelab-publish` (homelab-iac's repository registration on ci-runner-01,
  behind the same approval gate: an approved fork pull request could ask for it too, so the approver's rule covers it).
  The placement guard would need a notion of "a trusted label of a public repository" (a publication-like
  registration that is allowed beside the private ones and refused from `pull_request` workflows), and those jobs
  would take ci-runner-01's slots. It trades the escape-to-main-token path above for the approval gate alone.
  **SDK releases (TASK-113, 2026-12-07)**: no trusted label for them. A runner process holding the upload credential
  was proposed and withdrawn in review; publication credentials are used from the workstation instead
  ([ADR-028](/docs/decisions/adr-028-package-and-image-publication-credentials-live-in-phase-and), proposed).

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
  **the lead runs the preflight live and chooses the node from its output**; nothing here assumes pve-lab. Stopped
  guests may be left out only by name, and only if they cannot start by themselves (not `onboot=1`, not under HA);
  the plan does not carry that list, so it is recorded in TASK-078 next to the plan summary.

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
- **Network — open operator decision, to be taken before ci-runner-02 takes the public registrations**: a job
  container is masqueraded behind its runner VM's address and reaches all of `192.168.0.0/24` — the Proxmox APIs, the
  operator workstation, Phase, NetBox, pfSense's interface — and the internet. The operator's rule "do not execute
  untrusted contributed code on runners that possess … unrestricted access to the management network" is not met
  while this stays open. Either:
  - **apply**: `ci_runner_egress_filter: true` in `configure-ci-runner.yml`. It covers the pool hosts only, the
    hosts in `ci_runner_pool_hosts` — today **ci-runner-02** — which the playbook requires to be exactly the hosts
    with a public registration; **ci-runner-01 is never filtered** (its private jobs and the publication build, whose
    `RUN` steps use `podman0`, would otherwise lose the LAN: a firewall change nobody decided), and a configure there
    removes any egress table. On a pool host the runner's own `inet` table `ci_runner_egress` (forward hook, priority
    −10) accepts traffic from the Podman bridges (`podman*`) to `192.168.0.20:53` (udp, tcp) and `192.168.0.21:443` and
    drops the rest to `192.168.0.0/24`; the internet, and input to the runner itself (its cache server), are
    unaffected. It is loaded on every configure (it deletes and recreates only its own table), so a table missing
    from the live ruleset comes back. Implemented and tested (`tests/ci-runner.py` renders the table and runs `nft -c`
    where it can), **off by default**. Its limits: (a) it drops only `192.168.0.0/24`; other private ranges routed
    through the gateway stay reachable; (b) it fails open if the job bridges are not named `podman*` (netavark's
    default), and only the guide's step-8 probe, run with the filter on, proves the names; (c) jobs still reach every
    name behind the edge on 443 (each needs its own credential), not the hosts behind it directly; IPv6 is not
    filtered (the LAN routes none today).
  - **accept in writing** (in TASK-078), with the reason.
  The guide's step 5 stops until one of the two is recorded.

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

### Further isolation of the pool (follow-up, not implemented)

- **User namespaces**: rootful Podman with `userns = "auto"` (`/etc/containers/containers.conf`) gives each job
  container its own range of host UIDs, so root in a job is an unprivileged UID on the VM and a container escape
  lands without host root. To check before turning it on: forgejo-runner 13 passes no `--userns`, so the engine's
  default applies to job and service containers; `/etc/subuid` and `/etc/subgid` need a `containers` range large
  enough for the slots; the workspace volumes are created by the runner and must be writable by the mapped root
  (Podman chowns `:U`-style only on request); images unpacked per mapping cost disk on first use. Candidate for the
  pool only, after a probe run; not for ci-runner-01's publication build, which needs the real socket.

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
- Open operator decisions: the egress rule (before ci-runner-02 takes the public registrations); a trusted label for
  public repositories' main-only jobs; the per-agent write credential.
- Follow-ups: move homelab-iac's own validation workflows to `validation`; remove the alias labels; ci-runner-03 for
  public capacity; user namespaces on the pool; option b if the residual becomes unacceptable; verify the
  doku-tofu-modules tag protection (or pin the commit).
