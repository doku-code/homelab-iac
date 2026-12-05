---
id: ADR-025
title: "CI execution architecture: one validation label on a general-purpose runner pool, trusted publication and deployment apart"
summary: "One label, validation, on every pool runner; the Podman socket only on ci-runner-01's publication process; slots from vCPU and memory; ci-runner-02 on pve-lab."
type: decision
status: proposed
importance: 4
created: 2026-12-05
updated: 2026-12-05
tags: [decision, ci, runner, security, capacity]
component: execution
related: [ADR-008, ADR-014, ADR-021, ARCH-dokulab-program, GUIDE-ci-runners-the-pool-the-publication-process-rebuild-and-capa, REF-forgejo-runner-13-0-0-configuration-capacity-timeouts-contai]
related_tasks: [TASK-077, TASK-078, TASK-079, TASK-081]
related_milestones: [M024]
supersedes: []
superseded_by: []
---

# ADR-025: CI execution architecture

## Context

Measured by the lead on 2026-12-04 (read-only, Forgejo 17.0.1, forgejo-runner 13.0.0, Podman with a rootful socket):

- **One runner process does all validation**: `ci-runner-01` (VM 303 on `pve-compute`, 4 vCPU, 6 GiB, 48 GiB) with
  capacity 2 and six registrations (repositories homelab-iac, cem, forgejo-custom-theme, oss-archive; organizations
  doku-automation and doku-platform), one label each, all on `ci-base:1.0.0` except cem.
- **Queueing, not execution, is the bottleneck**: 183 runs in 7 days, 148 of them created while two others were in
  flight. Every homelab-iac push starts three jobs at once (Validate p50 168 s / p90 191 s / max 297 s, docs check
  16 s, wiki 19 s). Hosts are idle: 7-day CPU 1.6 % (`pve-compute`) and 3.6 % (`pve-lab`). Of the runner's 5.8 GiB
  in use, 4.5 GiB is page cache: two jobs and the system need about 1.3 GiB.
- **Trust boundary gap**: the one process lists `/run/podman/podman.sock` in `valid_volumes` (for
  `publish-ci-base.yml`). The organization registrations run pull-request workflows of public repositories,
  forks included ([program, CI policy](../architecture/dokulab-program.md)). A workflow that declares
  `container.volumes: [/run/podman/podman.sock:/var/run/docker.sock]` gets the rootful Podman API, which is root on
  the runner VM: its registry login, every other job, the network. A fork pull request can write such a workflow.
- Capacity: `pve-compute` 30 GiB, 26 assigned; `pve-lab` 28 GiB, 10.7 GiB free, 366 GiB free on its NVMe thin pool.
  `pve-lab` is the holding node for maintenance and hosts the disposable slots (`lab-disp-01..04`, 1–2 GiB each).

## Decision

### Labels and processes

| Label | Image | Served by | Who may send jobs | Host capability |
|---|---|---|---|---|
| `validation` | `ci-base:1.0.0` | every pool runner, process `main` | homelab-iac (repository registration), doku-automation and doku-platform (organization registrations); forgejo-custom-theme and oss-archive on ci-runner-01 | none |
| `homelab-iac`, `doku-ci`, `doku-platform-ci`, `forgejo-theme`, `oss-archive` | `ci-base:1.0.0` | as `validation` (aliases) | as today | none |
| `cem` | `cem-ci:1.0.3` | ci-runner-01, process `main` | cem | none |
| `homelab-publish` | `ci-base:1.0.0` | ci-runner-01, process `publish` (capacity 1) | homelab-iac only | `valid_volumes: [/run/podman/podman.sock]` |
| `homelab-deploy` | host | deploy-runner-01 (ADR-014) | homelab-iac, gated | the deployment wrapper |

1. **One general-purpose label, `validation`**, on every validation registration of every pool runner, always
   `ci-base` (a label means one image). New workflows use it; the old labels stay as aliases served by the same
   processes until every workflow has moved, then are removed. Each runner has its own registration per scope (a
   registration is a runner identity); no instance-wide registration, which would offer the pool to every
   repository of every account on the instance.
2. **Two processes on ci-runner-01, one on every other runner.** The validation process (`main`) lists no host path
   in `valid_volumes`, `docker_host: "-"`, `privileged: false`: no job can mount the socket. The publication process
   (`publish`) has its own registration, label, configuration, home and cache, and is the only place a job may mount
   the socket. Its registration is homelab-iac's alone; its workflows run on push to `main` or dispatch.
3. **Deployment stays on `homelab-deploy`** (ADR-014) and **no runner of the pool holds an infrastructure,
   deployment or publication credential** (ADR-008); the only secret on a pool VM is the registry read login, never
   mounted into a job.

### Capacity policy

- **Slots from size**: `min(vCPU, floor((memory GiB × 1024 − 1536) / 1536))`, computed by the playbook from the
  VM's facts (`-e ci_runner_capacity=N` overrides it). One vCPU per slot (Validate runs its tests one after another), 1.5 GiB
  per slot after 1.5 GiB for the system, the runner and Podman: about three times the measured need per job, the
  rest is page cache that keeps job images warm.
- **Limits per job container**: `--memory 2g --memory-swap 2g --cpus 2 --pids-limit 4096` (`container.options`; a
  workflow may ask for less memory, never more). A runaway job is capped; the slot formula sizes for the typical one.
- **Timeouts**: validation jobs 1 h (max observed 297 s), publication 2 h; on restart the runner gives running jobs
  10 min (`shutdown_timeout`; systemd waits 11 min).
- **pve-lab keeps headroom**: a pool runner there takes at most what leaves the disposable slots and one guest
  of another node room, and it is the **first guest stopped** when pve-lab must hold guests during maintenance: the
  pool degrades to ci-runner-01, it does not fail.

### Numbers (recommended)

| Runner | Node | vCPU | Memory | Disk | Slots | Change |
|---|---|---|---|---|---|---|
| ci-runner-01 | pve-compute | 4 | 6 → **8 GiB** | 48 GiB | 2 → **4** | +2 GiB, applies at the VM's next reboot |
| ci-runner-02 | pve-lab | 4 | 6 GiB | 48 GiB `local-lvm` | **3** | new, VM 304, 192.168.0.34 |
| **Pool** | | | | | 2 → **7** (+1 publication slot) | |

Seven slots run two homelab-iac pushes (three jobs each) and an SDK pull request at once; pve-compute keeps 2 GiB
unassigned, pve-lab 4.7 GiB (two medium disposable VMs or four small). If pve-compute cannot give 2 GiB, ci-runner-01
stays at 6 GiB and the formula gives it 3 slots (pool 6).

### Pull requests, public repositories and the network

- Untrusted code — any `pull_request` workflow, any branch of a public repository — runs only on validation labels.
  Validation processes offer no socket, no host path, no privilege; Forgejo gives fork pull requests no secrets.
- A workflow that reads a credential (a `v*` tag release with publication secrets, the wiki publication with the
  job token) runs on push to a protected ref or on dispatch. It may use a validation label when it needs no host
  capability; it must not restore a cache an untrusted ref could have written (the runner's cache server scopes
  caches by repository, not by ref).
- `homelab-publish` is homelab-iac's alone and never gets a `pull_request` workflow (`tests/ci-runner.py`). The
  remaining gap: Forgejo runs a pull request's own workflow files, so a fork pull request to homelab-iac could add a
  `pull_request` workflow on `homelab-publish`. Before the publication process is started, the lead verifies that
  Forgejo requires approval before running workflows of fork pull requests in homelab-iac (or that forks cannot
  open pull requests there); otherwise publication moves to a private repository.
- **Network today**: a job container is on a per-job Podman network, masqueraded behind its runner VM's address:
  it reaches the whole LAN (Proxmox APIs, NetBox, Phase, Forgejo, pfSense's interface, and — once the runners are
  monitored — the agents' metrics and log write paths, `ansible/vars/edge.yml`) and the internet. Nothing it can
  reach accepts it without a credential, except the write paths (it could push forged series). **Proposed, not
  implemented** (a firewall change, operator decision): an nftables rule on the runner VMs dropping forwarded traffic
  from container networks to `192.168.0.0/24` except the resolver `.20` (53) and the edge address `.21` (443 for
  `git.doku-lab.net`); the runner's own cache server is input traffic and stays reachable.

### Cache and image policy (outline; details are TASK-079)

- Job images are pinned by version, pulled once per runner and kept by the nightly clean-up (it keeps the images of
  the runner's labels and the named work caches, and removes other images, stale job containers and volumes no
  container uses).
- Each runner process has its own home and therefore its own cache server and database; the publication process
  never shares a cache with validation jobs. Caches are per runner: a hit depends on where the job lands. A shared
  cache (`cache.external_server`) and prebuilt runtime images (the 39 s of setup in Validate) are TASK-079's choice.

## Alternatives considered

- **Raise ci-runner-01 alone** (8 vCPU, 12 GiB, 7 slots): pve-compute has 4 GiB unassigned; one VM, one node and one
  disk remain the single point of failure for all CI.
- **One bigger runner on pve-lab** (8 vCPU, 10 GiB): takes all of pve-lab's free memory; no room for the disposable
  slots or for holding guests.
- **Several small runners on pve-lab** (2 vCPU / 3 GiB each, 1 slot each by the formula): each VM repeats the system,
  the runner, Podman, a 1.37 GB image copy and its registrations; fewer slots per GiB and more to patch.
- **A second process for validation instead of for publication**: would leave the socket in the process that serves
  fork pull requests.
- **Recommended**: ci-runner-01 to 8 GiB and one ci-runner-02 of 4 vCPU / 6 GiB on pve-lab: 3.5× the slots, two
  nodes, stoppable on pve-lab without losing CI.

## Consequences

- `publish-ci-base.yml` runs on `homelab-publish`. Other repositories need no change on the day (their labels are
  served by both runners); they move to `runs-on: validation` at their next change. Any workflow of another
  repository that mounts the socket stops working and must move to a trusted label of its own (none is known; the
  lead checks, see the [guide](../guides/ci-runners.md)).
- Four new registrations: ci-runner-01 `publish` (homelab-iac), ci-runner-02 for homelab-iac, doku-automation and
  doku-platform.
- Both runner VMs are monitored (Alloy) and have a Homepage card; Forgejo Actions metrics are TASK-081.
- Follow-ups: move homelab-iac's own validation workflows to `validation` once the pool serves it; remove the alias
  labels; decide the network restriction above; confirm the fork pull-request approval setting.
