---
id: REF-forgejo-runner-13-0-0-configuration-capacity-timeouts-contai
title: "forgejo-runner 13.0.0 configuration: capacity, timeouts, container options and limits, valid volumes, cache"
summary: What config.yml of forgejo-runner 13.0.0 offers for capacity, job and shutdown timeouts, container resource limits, valid_volumes, docker_host and the cache server, verified in the v13.0.0 source.
type: cli-reference
status: current
importance: 3
technology: forgejo-runner
version: 13.0.0
source: https://code.forgejo.org/forgejo/runner/src/tag/v13.0.0
source_authority: official
verified: 2026-12-05
created: 2026-12-05
updated: 2026-12-05
tags: [reference, external, cli, ci, runner]
related_tasks: [TASK-078]
related_milestones: [M024]
related_implementations: [ansible/roles/forgejo_runner/templates/config.yml.j2, ansible/playbooks/configure-ci-runner.yml]
---

# forgejo-runner 13.0.0 configuration: capacity, timeouts, container options and limits, valid volumes, cache

## Purpose

The keys of `config.yml` (`forgejo-runner daemon -c <file>`) that the CI runner pool uses (ADR-024,
`ansible/roles/forgejo_runner/templates/config.yml.j2`), and how the runner applies them. Read in the tag `v13.0.0`
of `code.forgejo.org/forgejo/runner`: `internal/pkg/config/config.example.yaml`, `internal/pkg/config/config.go`,
`act/container/docker/run.go`, `act/container/docker/cli.go`, `act/runner/run_context.go`,
`act/artifactcache/caches.go`.

## Commands

| Key | Meaning | Notes |
|---------|---------|-------|
| `runner.capacity` | jobs the process runs at once (default 1) | one process may hold several `server.connections`; they share these slots [verified: config.example.yaml] |
| `runner.timeout` | longest a job may run (example: `3h`) | the Forgejo instance may stop jobs sooner; a negative value is ignored with a warning [verified: config.go] |
| `runner.shutdown_timeout` | on TERM/INT, how long running jobs get before they are cancelled; unset or 0 cancels at once | systemd's `TimeoutStopSec` must be longer, or systemd kills the process first [inferred] |
| `server.connections.<name>` | `url`, `uuid`, `token` (or `token_url`), `labels`, `fetch_interval` | one registration per connection; a connection without labels uses `runner.labels` [verified: config.example.yaml] |
| `container.options` | extra `docker run` flags for every job and service container | parsed with docker's flag set (`addFlags` in cli.go): `--memory/-m`, `--memory-swap`, `--cpus`, `--pids-limit` exist; merged into `HostConfig` with override; `--network` is ignored with a warning; `privileged` stays off unless `container.privileged` [verified: run.go `mergeConfigOptions`, cli.go] |
| job `container.options` (workflow) | only some flags are taken from a workflow: volumes, binds, tmpfs, `--memory` (refused if larger than the runner's), hostname, user, group-add, health check | a workflow cannot raise `--cpus` or `--pids-limit` [verified: run.go `mergeJobOptions`] |
| `container.valid_volumes` | glob list of volumes and bind mounts a job (or service) may mount; empty allows none | the job's own internal volumes (workdir, env) are always allowed [verified: run_context.go `GetBindsAndMounts`] |
| `container.docker_host` | `-` or empty: nothing mounted; `automount`; or a URL mounted at `/var/run/docker.sock` | the engine itself comes from `DOCKER_HOST` [verified: config.example.yaml] |
| `container.network` | `host`, `bridge`, a network name, or empty: a network created per job | |
| `cache.enabled`, `cache.dir`, `cache.port`, `cache.external_server` | built-in cache server for `actions/cache`; `dir` defaults to `$HOME/.cache/actcache` | the server opens `bolt.db` in that directory with an exclusive lock and a 5 s timeout: **two processes with the same `HOME` and no `cache.dir` cannot both start their cache** [verified: caches.go] |

## Usage example

```yaml
runner:
  capacity: 3
  timeout: 1h
  shutdown_timeout: 10m
container:
  network: ""
  privileged: false
  options: "--memory 2g --memory-swap 2g --cpus 2 --pids-limit 4096"
  valid_volumes: ["oss-archive-cache"]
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

- Limits act through the engine: with rootful Podman on Debian 13 (cgroups v2) `--memory`, `--cpus` and
  `--pids-limit` are enforced by Podman; not observed on a runner yet [unverified: project].
- Act's per-job volumes (`act-…-env`, workdir) are removed after the job; a killed runner leaves them behind, which
  is why the pool's clean-up removes dangling volumes older than a day [verified: run_context.go; observed: 20 GB
  reclaimable on ci-runner-01, 2026-12-04].
- Podman 5.4 `volume ls` supports `--filter dangling=true` and `--filter until=`; different keys must all match
  [verified: docs.podman.io v5.4.2].

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-05 | read the v13.0.0 tag's source (shallow clone of code.forgejo.org/forgejo/runner) | as above |
| 2026-12-05 | `tests/ci-runner.py` renders the role's template with the pool's values | passes; not yet run against a live runner |
