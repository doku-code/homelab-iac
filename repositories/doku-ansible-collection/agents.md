---
title: AGENTS.md
description: ''
published: true
tags: []
editor: markdown
---

# AGENTS.md

> **Source:** doku-automation/doku-ansible-collection · commit [3fc773407d39](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/commit/3fc773407d39bd6799d66d8cc60d88a4d6efa019/AGENTS.md) · `AGENTS.md` · [on v0.1.0](https://git.doku-lab.net/doku-automation/doku-ansible-collection/src/tag/v0.1.0/AGENTS.md)

Guidance for people and agents changing this repository.

## What this is

The Ansible collection `doku.infra` (`galaxy.yml`). Roles live in `roles/<name>/` and are consumed as
`doku.infra.<name>` from a Git tag. Consumers (homelab-iac first) keep their site values in their inventory.

## Rules

- No site values in a role (or in top-level `plugins/`, `playbooks/`): no DokuLab names, no private (RFC 1918)
  addresses, no `/srv/` paths, no Infisical or Phase references, no host names, no secrets. Site values go in
  the consumer; `make pytest` scans for all but the last two. `tests/fixtures/homelab-iac` holds verbatim
  homelab-iac files as test data and is exempt.
  Examples in tests and docs use RFC 5737 addresses (`198.51.100.0/24`, `203.0.113.0/24`) and neutral paths.
- Every role variable is prefixed with the role name, has a default in `defaults/main.yml` unless it is
  required, and is documented in `meta/argument_specs.yml` (type, default, description). Keep the two in step.
- A behaviour change of an existing role is a breaking change: say so in `CHANGELOG.md` and bump the version
  accordingly. Changing a default that a consumer relies on counts.
- When a role takes over a consumer's role, add or update its row in the README table "homelab-iac adoption".
  Adoption must not change a byte on a live host: any wording in a rendered file is a variable the consumer can
  set, and `tests/behaviour` compares renders with verbatim copies of the consumer's templates.
- New role: add `tests/playbooks/<role>.yml` (syntax-check only) and list it in `CHANGELOG.md`.
- Tool versions are pinned: Python dependencies in `requirements-*.in`, locked with hashes by `make lock` into
  `requirements-*.txt` (never edit those by hand, install with `--require-hashes`); collections in
  `tests/requirements.yml`; action SHAs in `.forgejo/workflows/`. Renovate proposes updates. When ansible-core moves to a new minor,
  update `meta/runtime.yml`, `.ansible-lint` (`supported_ansible_also`) and rename
  `tests/sanity/ignore-<minor>.txt`.
- Workflows: actions pinned by full commit SHA; `${{ }}` only in `env:`, never inside `run:` (both checked by
  `tests/policy/test_workflows.py`). In `release.yml` only the `release` job has a write token, only its last
  step sees it, and that job runs no third-party Python code.
- Artifacts between jobs: `forgejo/upload-artifact` / `forgejo/download-artifact`, pinned to the fork's
  "disable GHES check" patch commits (reachable from the floating `v4` tags only). Never upstream
  `actions/upload-artifact` / `actions/download-artifact` v4+, nor the fork's `v4.x.y` release tags (plain
  upstream mirrors): both fail on Forgejo with `GHESNotSupportedError`.

## Checks

Run `make check verify-install` before proposing a change. Nothing here converges a real host and nothing
needs containers or credentials; `make behaviour` only renders into a scratch directory or stops at an input
check on localhost.
