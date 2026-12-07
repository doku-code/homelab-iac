---
title: AGENTS.md — doku-secrets-sdk
description: ''
published: true
tags: []
editor: markdown
---

# AGENTS.md — doku-secrets-sdk

> **Source:** doku-automation/doku-secrets-sdk · commit [d161b01327a8](https://git.doku-lab.net/doku-automation/doku-secrets-sdk/src/commit/d161b01327a80a267cd848b18793260d1e4b0250/AGENTS.md) · `AGENTS.md` · [on v0.1.0](https://git.doku-lab.net/doku-automation/doku-secrets-sdk/src/tag/v0.1.0/AGENTS.md)

Instructions for coding agents working in this repository.

## Scope

- This repository is the `doku-secrets` Python package (`src/doku_secrets`): explicit access to two secret stores,
  `phase` (Phase CLI) and `recovery` (age-encrypted JSON bundle), as a library and the `doku-secrets` command.
- In scope: the store back ends, configuration, the commands `run`, `set`, `list-keys`, `verify`,
  `recovery-export`, the Python API, tests, packaging, CI.
- Out of scope: deploying Phase, managing age keys, consumer repositories (homelab-iac and others call this
  package; change them there), other stores (Infisical support was dropped on purpose).

## Commands

```sh
python -m venv .venv && .venv/bin/pip install -e '.[test]'
.venv/bin/ruff check .                 # lint
.venv/bin/ruff format --check .        # formatting (apply with: .venv/bin/ruff format .)
.venv/bin/pytest -q                    # offline tests
.venv/bin/python -m build              # sdist + wheel into dist/
```

All four must pass before a change is reported or committed.

## Rules

1. **Never print, log or pass a secret value as an argument.** Values travel through the environment of the `run`
   child, standard input, or a 0600 temporary file in a 0700 directory. Output and error messages contain paths,
   counts and key names only. Output of a failed store command is withheld; raise errors `from None`.
2. **No default store and no fallback.** The store comes only from the argument, `DOKU_SECRETS_STORE` or a store
   file the caller names. Never add a default, never try the other store when one fails, never let the TOML
   file choose the store.
3. **No environment-specific defaults in code.** Hostnames, applications, environments, bootstrap paths and file
   locations are configuration (`DOKU_SECRETS_*`, TOML, arguments). A test asserts the package source contains
   no DokuLab hostname.
4. **Standard library only** at runtime. A new runtime dependency needs a stated justification and the lead's
   approval.
5. **Tests stay offline.** Use the fake `phase` and `age` in `tests/conftest.py`; never contact a real Phase,
   Forgejo or other homelab service. The `world` fixture fails any test whose CLI output or store-command argv
   contains a synthetic value — keep every value used in a test registered (`SOURCE` or `world.extra_values`).
6. **Compatibility.** Keep the recovery bundle format (`{"/path": {"KEY": "value"}}`, age-encrypted) readable,
   and keep the CLI's exit codes (0 ok, 1 verify mismatch, 2 refusal/error) stable.
7. **Versioning.** `__version__` in `src/doku_secrets/__init__.py` is the single source; bump it and add a
   `CHANGELOG.md` entry together. Released versions are immutable in the registry.
8. **CI supply chain.** Pin every action to a full commit SHA with the version in a comment. The upload tool
   comes only from `.forgejo/requirements/upload.txt` (hash-pinned, `--require-hashes`); regenerate it with the
   command in `upload.in`, never edit hashes by hand. Publishing secrets go only into the upload step's `env`.
9. **Git.** Conventional Commits (`feat(sdk): …`, `fix(…)`, `test(…)`, `docs(…)`, `ci: …`), small coherent
   commits. Never commit `.venv/`, `dist/`, `.reference/`, bundles (`*.age`), tokens or real values.
   Workers do not push, tag or publish; the lead does.
