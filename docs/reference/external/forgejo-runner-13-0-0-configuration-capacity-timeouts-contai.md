---
title: 'forgejo-runner 13.0.0 configuration: capacity, timeouts, container options and limits, valid volumes, cache'
description: What config.yml of forgejo-runner 13.0.0 offers for capacity, job and shutdown timeouts, container resource limits, valid_volumes, docker_host and the cache server, verified in the v13.0.0 source.
published: true
tags:
- cli-reference
- current
- reference
- external
- cli
- ci
- runner
editor: markdown
date: '2026-12-09T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# forgejo-runner 13.0.0 configuration: capacity, timeouts, container options and limits, valid volumes, cache

> **ID:** REF-forgejo-runner-13-0-0-configuration-capacity-timeouts-contai · **Type:** cli-reference · **Status:** current · **Updated:** 2026-12-09 · **Source:** Homelab/homelab-iac · commit [8d051ee3e526](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/8d051ee3e5263dcc6cb98cd610ca45dda8f320c6/docs/reference/external/forgejo-runner-13-0-0-configuration-capacity-timeouts-contai.md) · `docs/reference/external/forgejo-runner-13-0-0-configuration-capacity-timeouts-contai.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/forgejo-runner-13-0-0-configuration-capacity-timeouts-contai.md)
>
> **Related:** [TASK-078 — General-purpose runner pool: ci-runner-02 on pve-lab through IaC, shared label, tuned capacity on ci-runner-01](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-078-general-purpose-runner-pool-ci-runner-02-on-pve-lab-through.md) · [M024 — CI/CD performance: runner pool, runtime images, caching, workflow architecture and observability](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M024-ci-cd-performance-runner-pool-runtime-images-caching-workflo.md)

## Purpose

The keys of `config.yml` (`forgejo-runner daemon -c <file>`) that the CI runner pool uses (ADR-025,
the `config.yml.j2` of the role `doku.infra.forgejo_runner`), and how the runner applies them. Read in the tag `v13.0.0`
of `code.forgejo.org/forgejo/runner`: `internal/pkg/config/config.example.yaml`, `internal/pkg/config/config.go`,
`act/container/docker/run.go`, `act/container/docker/cli.go`, `act/runner/run_context.go`,
`act/artifactcache/caches.go`.

## Commands

| Key | Meaning | Notes |
|---------|---------|-------|
| `runner.capacity` | jobs the process runs at once (default 1) | one process may hold several `server.connections`; they share these slots \[verified: config.example.yaml\] |
| `runner.timeout` | longest a job may run (example: `3h`) | the Forgejo instance may stop jobs sooner; a negative value is ignored with a warning \[verified: config.go\] |
| `runner.shutdown_timeout` | on TERM/INT, how long running jobs get before they are cancelled; unset or 0 cancels at once | systemd's `TimeoutStopSec` must be longer, or systemd kills the process first \[inferred\] |
| `server.connections.<name>` | `url`, `uuid`, `token` (or `token_url`), `labels`, `fetch_interval` | one registration per connection; a connection without labels uses `runner.labels` \[verified: config.example.yaml\] |
| `runner.envs`, `runner.env_file` | "Extra environment variables to run jobs" (a map; or a file, ignored when empty or missing) | every job of that process gets them, whatever its workflow says, unmasked in its log: never a credential here (TASK-113, ADR-028) \[verified: config.example.yaml at v13.0.0, read 2026-12-07\] |
| `container.options` | extra `docker run` flags for every job and service container | parsed with docker's flag set (`addFlags` in cli.go): `--memory/-m`, `--memory-swap`, `--cpus`, `--pids-limit` exist; merged into `HostConfig` with override; `--network` is ignored with a warning; `privileged` stays off unless `container.privileged` \[verified: run.go `mergeConfigOptions`, cli.go\] |
| `container.options` `--cgroup-parent` | parsed (cli.go) and merged with the rest of `HostConfig` | puts every job and service container under one cgroup, e.g. a systemd slice with `MemoryMax`; Podman's compatible API takes `HostConfig.CgroupParent` \[verified: cli.go, run.go; Podman side unverified: project\] |
| job `container.options` and `services.<id>.options` (workflow) | only these flags are taken from a workflow: `-v/--volume` (binds and volumes), `--tmpfs`, `--memory` (refused if larger than the runner's), `--hostname`, `--user`, `--group-add`, `--health-*` | everything else a workflow writes there is parsed and **dropped**: `--mount`, `--privileged`, `--cap-add`, `--pid`, `--userns`, `--device`, `--cgroup-parent`, `--cpus`, `--pids-limit`, `--network` \[verified: run.go `mergeJobOptions`\] |
| `container.valid_volumes` | glob list of volumes and bind mounts a job (or service) may mount; empty allows none | checked in `sanitizeConfig` after all options are merged: each bind is parsed and kept only if its **source** matches; each mount likewise by `Source` only (a mount's type and volume options are not looked at); anything else is dropped with the warning `[<source>] is not a valid volume, will be ignored` and the job still runs. The job's own internal volumes (workdir, env) are always allowed \[verified: run.go `sanitizeConfig`, run_context.go `GetBindsAndMounts`\] |
| workflow `container.volumes` | `name:/path` becomes a named-volume mount (type volume, no options); an absolute path or a string without `:` becomes a bind | so a workflow cannot pass volume options (`volume-opt=type=none,o=bind,device=/`): those exist only for `--mount`, which a workflow cannot set. A named volume that does not exist yet is created by the engine as a plain local volume on first use \[verified: run_context.go `GetBindsAndMounts`, run.go `create`\] |
| `container.docker_host` | `-` or empty: nothing mounted; `automount`; or a URL mounted at `/var/run/docker.sock` | the engine itself comes from `DOCKER_HOST` \[verified: config.example.yaml\] |
| `container.network` | `host`, `bridge`, a network name, or empty: a network created per job | |
| `cache.enabled`, `cache.dir`, `cache.port`, `cache.external_server` | built-in cache server for `actions/cache`; `dir` defaults to `$HOME/.cache/actcache` | the server opens `bolt.db` in that directory with an exclusive lock and a 5 s timeout: **two processes with the same `HOME` and no `cache.dir` cannot both start their cache** \[verified: caches.go\] |

## Usage example

```yaml
runner:
  capacity: 3
  timeout: 1h
  shutdown_timeout: 10m
container:
  network: ""
  privileged: false
  options: "--memory 2g --memory-swap 2g --cpus 2 --pids-limit 4096 --cgroup-parent=ci-jobs.slice"
  valid_volumes: []          # only work caches of this host's registrations, never a host path
  docker_host: "-"
server:
  connections:
    homelab-iac:
      url: "https://git.doku-lab.net/"
      uuid: "<from the store>"
      token: "<from the store>"
      labels: ["validation:docker://git.doku-lab.net/doku-code/ci-base:1.0.0"]
```

## Known limitations

- `valid_volumes` decides by name only. A named volume listed there is shared by every job the process runs, from
  every registration it holds: one repository's jobs can write what another's restore. The pool therefore lists
  only the work caches of the registrations a host holds (ADR-025).

- Limits act through the engine: with rootful Podman on Debian 13 (cgroups v2) `--memory`, `--cpus` and
  `--pids-limit` are enforced by Podman; not observed on a runner yet \[unverified: project\].
- Act's per-job volumes (`act-…-env`, workdir) are removed after the job; a killed runner leaves them behind, which
  is why the pool's clean-up removes dangling volumes older than a day \[verified: run_context.go; observed: 20 GB
  reclaimable on ci-runner-01, 2026-12-04\].
- Podman 5.4 `volume ls` supports `--filter dangling=true` and `--filter until=`; different keys must all match
  \[verified: docs.podman.io v5.4.2\].

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-05 | read the v13.0.0 tag's source (shallow clone of code.forgejo.org/forgejo/runner) | as above |
| 2026-12-05 | `tests/ci-runner.py` renders the role's template with the pool's values | passes; not yet run against a live runner |
| 2026-12-05 | re-read `mergeJobOptions`, `sanitizeConfig`, `GetBindsAndMounts` and the service container path (review round 1) | job and service options as above; `--mount` and volume options cannot come from a workflow |
