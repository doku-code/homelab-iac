---
title: Changelog
description: ''
published: true
tags: []
editor: markdown
---

# Changelog

> **Source:** doku-automation/doku-secrets-sdk · commit [d161b01327a8](https://git.doku-lab.net/doku-automation/doku-secrets-sdk/src/commit/d161b01327a80a267cd848b18793260d1e4b0250/CHANGELOG.md) · `CHANGELOG.md` · [on v0.1.0](https://git.doku-lab.net/doku-automation/doku-secrets-sdk/src/tag/v0.1.0/CHANGELOG.md)

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-04

First release, extracted from homelab-iac `scripts/secrets.py` (ADR-004).

### Added

- Package `doku-secrets` (import `doku_secrets`, command `doku-secrets`), Python 3.11+, standard library only.
- Stores `phase` (Phase CLI: `phase secrets export/import/update`) and `recovery` (age-encrypted JSON bundle,
  read-only, same format as the homelab-iac bundle).
- Explicit store selection through `--store`, `DOKU_SECRETS_STORE` or a caller-named store file; no default and
  no fallback between stores.
- Commands `run PATH... -- COMMAND`, `set PATH` (KEY=VALUE on standard input, read back and compared),
  `list-keys PATH`, `verify [--compare-recovery] [PATH...]`, `recovery-export` (atomic, refuses empty paths).
- Configuration from an optional TOML file, `DOKU_SECRETS_*` variables and command-line options; no
  environment-specific defaults.
- Python API: `load`, `list_keys`, `run`, `set_secret`, `set_secrets`, `verify`, `recovery_export`,
  `secret_env`, `child_env`, `load_config`/`Config`, and typed errors under `SecretsError`.
- `run` refuses loader and interpreter variables (`LD_PRELOAD`, `PATH`, `PYTHONPATH`, `BASH_ENV`, ...) as secret
  keys (`ForbiddenKeyError`). Errors about input name line numbers only, never content.
- Offline tests with fake `phase` and `age` executables; CI on `doku-ci`; release to the Forgejo PyPI registry
  on `v<version>` tags of commits on `main`, uploaded from a hash-pinned twine venv.

### Changed (compared with homelab-iac `scripts/secrets.py`)

- `verify` checks that paths hold secrets and optionally compares the live store with the recovery bundle,
  instead of comparing Infisical with Phase.
- Settings are renamed to `DOKU_SECRETS_*` (`SECRET_STORE` → `DOKU_SECRETS_STORE`, `PHASE_APP` →
  `DOKU_SECRETS_PHASE_APP`, `AGE_IDENTITY_FILE` → `DOKU_SECRETS_AGE_IDENTITY`, `AGE_RECIPIENTS_FILE` →
  `DOKU_SECRETS_AGE_RECIPIENTS`, `SECRETS_RECOVERY_BUNDLE` → `DOKU_SECRETS_RECOVERY_BUNDLE`); the store file
  must be named by the caller (`--store-file .local/secret-store`).

### Removed

- Infisical support, and the `inventory` and `migrate` commands that only served the Infisical migration.

[0.1.0]: https://git.doku-lab.net/doku-automation/doku-secrets-sdk/releases/tag/v0.1.0
