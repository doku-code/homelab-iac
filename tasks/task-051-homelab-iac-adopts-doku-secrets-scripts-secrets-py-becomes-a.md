---
title: 'TASK-051 — homelab-iac adopts doku-secrets: scripts/secrets.py becomes a thin consumer of the pinned package'
description: homelab-iac installs doku-secrets at an exact version from the private registry and keeps its command line and Make targets working unchanged.
published: true
tags:
- task
- completed
- program
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-04T00:00:00.000Z'
---

# TASK-051 — homelab-iac adopts doku-secrets: scripts/secrets.py becomes a thin consumer of the pinned package

> **ID:** TASK-051 · **Type:** task · **Status:** completed · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [1318b353b2a0](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/1318b353b2a0104b226243d5529ed8a3cbe7cc4a/tasks/TASK-051-homelab-iac-adopts-doku-secrets-scripts-secrets-py-becomes-a.md) · `tasks/TASK-051-homelab-iac-adopts-doku-secrets-scripts-secrets-py-becomes-a.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-051-homelab-iac-adopts-doku-secrets-scripts-secrets-py-becomes-a.md)
>
> **Related:** [DokuLab engineering program](/docs/architecture/dokulab-program) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [TASK-050 — doku-secrets-sdk v0.1.0: the secret-store client as a package](/tasks/task-050-doku-secrets-sdk-v0-1-0-the-secret-store-client-as-a-package) · [TASK-049 — Forgejo program conventions: organization CI runners, branch protection, package and bot credentials](/tasks/task-049-forgejo-program-conventions-organization-ci-runners-branch-p)

## Goal

The authoritative consumer uses the published package without changing any operator command.

## Context

- Program roadmap and conventions: [DokuLab engineering program](/docs/architecture/dokulab-program);
  authorization: [ADR-021](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv).

## Acceptance criteria

- [x] `requirements-doku.txt` pins `doku-secrets==0.1.0` by wheel and sdist hash with the Forgejo registry as the **only** index (`--index-url`, `--require-hashes --no-deps`); never `--extra-index-url` and never in `requirements-controller.txt`, because pip takes the highest version from any index it is given (dependency confusion). The registry is read anonymously: no credential at all
- [x] `scripts/secrets.py` delegates to the package and keeps the homelab configuration (paths, host) as data
- [x] `tests/secrets.py` and every Make target using it pass; one real read-only `secrets.py run` observed
- [x] Validate CI on main passes with the package installed

## Verification

Commands are fixed when the work is assigned; the release and consumer checks are run by the lead.

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| tests/secrets.py | existing offline suite unchanged (fake infisical/phase, real age): store selection, run, set, migrate, verify, recovery bundle, no value printed; new `delegation()`: run/set/recovery-export on phase call the package with the homelab configuration (app, env, host, bootstrap paths), DOKU_SECRETS_* ignored, Infisical never calls the package; new `pinned_install()`: one index (Forgejo), no extra index, two hashes, setup-controller installs with --require-hashes, an offline wheel with other bytes is refused | `.venv/bin/python tests/secrets.py` | pass |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Install | worker: `pip install --require-hashes --no-deps -r requirements-doku.txt` installs 0.1.0; the downloaded wheel and sdist match the pinned hashes and the registry's simple page; one appended byte → pip refuses (THESE PACKAGES DO NOT MATCH THE HASHES) | 8f81eb8 | 2026-12-04 |
| Script | Phase and the recovery bundle through doku_secrets (load, secret_env, set_secrets, recovery_export, check_paths, write_bundle); stays local because the package has no Infisical store: Infisical reads/writes, inventory, the Infisical-vs-Phase compare of verify and migrate, the Infisical branch of recovery-export. Package config built with environ={}: the store is still chosen only by SECRET_STORE or .local/secret-store. Accepted changes: run refuses loader/interpreter keys (LD_PRELOAD, PATH, ...) in every store; some Phase error wordings; migrate applies the package's key/value checks. The worker's deny rule on secrets.py (worker settings) kept it from editing the script: the lead applied and tested the worker's draft | integrate/task-051 | 2026-12-04 |
| Mutation | the new tests fail with an extra index in requirements-doku.txt and with the previous (non-delegating) script | local | 2026-12-04 |
| Real read | `SECRET_STORE=phase scripts/secrets.py run /plane -- …` from the venv and from system python3 (re-exec into .venv): key present, exit 0; an empty path: `phase: no secrets at /no-such-path`, exit 2 (values not printed) | lead workstation | 2026-12-04 |
| Not exposed yet | the package's `verify --compare-recovery` (stale bundle check) and `list-keys` are not homelab commands | open | 2026-12-04 |
| Review | review-051: no blocker; 4 should-fix and 4 nits, all fixed by the lead. The re-exec runs only when the file is run, once (marker HOMELAB_SECRETS_REEXEC), and an import never replaces the process; scripts/k3s-lab.py and scripts/qualify-pg-backend.py imported scripts/secrets.py instead of the standard library `secrets` (a pre-existing AttributeError): they use os.urandom now. Infisical folders that are not valid Phase paths stop verify and migrate before any write. The package's temporary dotenv goes under .local/tmp (0700), never TMPDIR. The identity is asked only when the recovery store is read. "Not installed" and "not the pinned version" are told apart. The install is `--isolated --only-binary :all:`. Renovate leaves requirements-doku.txt alone. New tests: Infisical loader-key refusal, invalid folders, DOKU_SECRETS_CONFIG ignored, the TMPDIR location, the bounded re-exec (each mutant caught); the pin checks moved to tests/doku-packages.py, which CI runs (validate.yml cannot name the secrets script) | integrate/task-051 | 2026-12-04 |
| Make targets | the disposable-VM targets call the doku-secrets CLI with `--config doku-secrets.toml --store-file .local/secret-store` (the bare CLI had no store); tests/secrets.py checks the file equals the script's settings; `make disposable-vm-list` read /netbox through it (then stopped: doku-netbox is TASK-053's) | integrate/task-051 | 2026-12-04 |
| Main | fast-forward to 1315cc6 (verified first as claude-worker: all 15 Validate tests, quality, harness, docs maps, gitleaks, the hardened install); Validate on main green: setup-controller installed doku-secrets 0.1.0 from the Forgejo index, tests/doku-packages.py passed | 1315cc6 | 2026-12-04 |
| Live | the NetBox autosync timer's next cycle (16:45 UTC) ran on the new script through system python3 (re-exec into .venv): /pve-management and /netbox read, `applied: 0 to create, 0 to update, nothing deleted`, service finished | journalctl --user -u netbox-autosync | 2026-12-04 |

## Completion summary

scripts/secrets.py delegates Phase and the recovery bundle to doku-secrets 0.1.0, installed hash-pinned from the Forgejo registry only; Infisical stays local until it is retired. The disposable-VM targets use the package's CLI with doku-secrets.toml. Open, optional: the package's `verify --compare-recovery` and `list-keys` are not homelab commands yet.
