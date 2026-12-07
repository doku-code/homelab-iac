---
title: doku-secrets-sdk
description: ''
published: true
tags: []
editor: markdown
---

# doku-secrets-sdk

> **Source:** doku-automation/doku-secrets-sdk · commit [d161b01327a8](https://git.doku-lab.net/doku-automation/doku-secrets-sdk/src/commit/d161b01327a80a267cd848b18793260d1e4b0250/README.md) · `README.md` · [on v0.1.0](https://git.doku-lab.net/doku-automation/doku-secrets-sdk/src/tag/v0.1.0/README.md)

Secret-store access for DokuLab automation, as the Python package **`doku-secrets`** (import `doku_secrets`,
command `doku-secrets`). It replaces the homelab-iac `scripts/secrets.py` client (ADR-004):

- **Explicit store selection.** `phase` (Phase, through its CLI) or `recovery` (an age-encrypted JSON bundle).
  There is no default store and no fallback from one store to the other.
- **Run with secrets.** `doku-secrets run /path -- command` hands the secrets of the named paths to one child
  process through its environment. Values never appear in an argument list, in output or in error messages.
- **Write, verify, recover.** `set` writes and reads back by value, `verify` checks paths and compares the live
  store with the recovery bundle, `recovery-export` writes the bundle that rebuilds everything below Phase.

Python 3.11 or later; no runtime dependency beyond the standard library. The `phase` CLI is needed for the
`phase` store and `age` for the `recovery` store.

## Install

The package is published to the Forgejo PyPI registry of the `doku-automation` organisation. Use
`--index-url` for that registry (not `--extra-index-url`, which allows dependency confusion) and pin the version:

```sh
pip install --index-url https://<forgejo>/api/packages/doku-automation/pypi/simple doku-secrets==0.1.0
```

`doku-secrets` has no dependencies, so the command above is complete. When the same install also needs
packages from the public index, give the public index as an extra index **after** the Forgejo one, and pin
everything:

```sh
pip install --index-url https://<forgejo>/api/packages/doku-automation/pypi/simple \
            --extra-index-url https://pypi.org/simple \
            doku-secrets==0.1.0 other-package==1.2.3
```

A private organisation needs credentials for the registry (a `read:package` token). Keep the token out of index
URLs, command lines and shell history. pip and uv read it from `~/.netrc`:

```sh
# ~/.netrc, mode 0600 (chmod 600 ~/.netrc)
machine <forgejo>
login <user>
password <read:package token>
```

With uv, name the index in `pyproject.toml` or `uv.toml` and pass the credentials through the environment, for
example from a secret store or CI secret:

```toml
[[tool.uv.index]]
name = "doku"
url = "https://<forgejo>/api/packages/doku-automation/pypi/simple"
explicit = true

[tool.uv.sources]
doku-secrets = { index = "doku" }
```

```sh
export UV_INDEX_DOKU_USERNAME=<user> UV_INDEX_DOKU_PASSWORD=<read:package token>
```

For development:

```sh
python -m venv .venv && .venv/bin/pip install -e '.[test]'
```

## Selecting the store

Exactly one of these chooses the store; earlier entries win, and an invalid value is an error, never a reason
to try the next source:

1. the argument: `--store phase|recovery` (CLI) or `store="phase"` (Python);
2. the environment: `DOKU_SECRETS_STORE=phase|recovery`;
3. a store file the caller names: `--store-file FILE` (CLI) or `Config(store_file=...)` (Python), holding one
   word, e.g. homelab-iac's `.local/secret-store`.

Without any of them every command refuses with exit code 2 before contacting a store. The TOML configuration file
cannot choose the store.

## Configuration

Nothing environment-specific has a default. Settings come from an optional TOML file, then `DOKU_SECRETS_*`
variables, then command-line options (highest precedence). Each command checks only the settings it needs and
names the missing variable when one is absent.

| Setting | Option | Environment variable | TOML | Needed by |
| --- | --- | --- | --- | --- |
| Store | `--store` | `DOKU_SECRETS_STORE` | — | everything |
| Store file | `--store-file` | — | — | (alternative to the store) |
| Configuration file | `--config` | `DOKU_SECRETS_CONFIG` | — | optional |
| Phase host (URL) | `--phase-host` | `DOKU_SECRETS_PHASE_HOST` | `[phase] host` | optional; exported to `phase` as `PHASE_HOST` |
| Phase application | `--phase-app` | `DOKU_SECRETS_PHASE_APP` | `[phase] app` | `phase` store |
| Phase environment | `--phase-env` | `DOKU_SECRETS_PHASE_ENV` | `[phase] env` | `phase` store |
| Bootstrap paths | `--bootstrap-path` (repeat) | `DOKU_SECRETS_BOOTSTRAP_PATHS` (comma or space separated) | `[recovery] bootstrap_paths` | `recovery-export`, `verify` without paths |
| Recovery bundle | `--recovery-bundle` | `DOKU_SECRETS_RECOVERY_BUNDLE` | `[recovery] bundle` | `recovery` store, `recovery-export` |
| age identity (private) | `--age-identity` | `DOKU_SECRETS_AGE_IDENTITY` | `[recovery] identity` | `recovery` store |
| age recipients (public) | `--age-recipients` | `DOKU_SECRETS_AGE_RECIPIENTS` | `[recovery] recipients` | `recovery-export` |

When the Phase host is not set, the `phase` CLI uses its own configuration (its login, or a `PHASE_HOST` already
in the environment). Phase authentication (`phase auth` or `PHASE_SERVICE_TOKEN`) is the CLI's business and is
inherited unchanged. Relative file paths in the TOML file are resolved next to that file; `~` is expanded.
Unknown sections or keys are rejected so typos do not pass silently.

```toml
# secrets.toml — example values, not defaults
[phase]
host = "https://phase.example.org"
app = "my-app"
env = "production"

[recovery]
bootstrap_paths = ["/hypervisor", "/postgresql", "/k3s", "/ingress", "/phase"]
bundle = "../.local/recovery/secrets.json.age"
recipients = "../recovery/recipients.txt"
identity = "~/.config/age/operator.txt"
```

## Command line

```text
doku-secrets [options] run PATH [PATH ...] -- COMMAND [ARG ...]
doku-secrets [options] set PATH                 # KEY=VALUE lines on standard input
doku-secrets [options] list-keys PATH
doku-secrets [options] verify [--compare-recovery] [PATH ...]
doku-secrets [options] recovery-export
```

Paths look like `/k3s` or `/apps/grafana` (lower-case letters, digits, `-`). Exit codes: `0` success, `1`
`verify` found an empty or mismatching path, `2` refusal or store error, `127`/`126` the command for `run`
cannot be started; otherwise `run` exits with the command's own status (the process is replaced by it).

```sh
export DOKU_SECRETS_CONFIG=$PWD/secrets.toml

# Run OpenTofu with the secrets of two paths in its environment (and only those paths).
doku-secrets --store phase run /hypervisor /k3s -- tofu plan

# Create or update keys; values come from standard input, the output lists key names only.
printf 'HEADLAMP_ADMIN_TOKEN=%s\n' "$(openssl rand -hex 32)" | doku-secrets --store phase set /headlamp

# Key names at a path.
doku-secrets --store phase list-keys /postgresql

# Every bootstrap path holds secrets, and the recovery bundle is current.
doku-secrets --store phase verify --compare-recovery

# Write the age-encrypted recovery bundle from the live store.
doku-secrets --store phase recovery-export

# The day Phase is down: run from the bundle (needs the operator's age identity).
DOKU_SECRETS_AGE_IDENTITY=~/.config/age/operator.txt doku-secrets --store recovery run /k3s -- ./rebuild.sh
```

`set` skips blank lines and lines starting with `#`; keys must match `[A-Z][A-Z0-9_]*` and values must be non-empty
(one line each). Each value is read back after writing and compared; a difference fails with the key name. A
malformed line is reported by its line number only, never by any part of its content: a bare base64 token pasted
on its own line would otherwise split at its `=` padding and look like a key.

`verify` without paths checks the bootstrap paths. With `--compare-recovery` (store `phase`) it also opens the
bundle and reports per path the keys that are missing from the bundle or hold a different value (`MISMATCH`), so a
stale bundle is noticed before it is needed.

`recovery-export` refuses when any bootstrap path is empty and writes atomically: a failed export never replaces
a good bundle. The bundle format (`{"/path": {"KEY": "value"}}` encrypted with age) is the one homelab-iac's
`scripts/secrets.py` wrote, so existing bundles still open.

## Python API

```python
import doku_secrets
from doku_secrets import Config, load_config, SecretsError

# Settings from the environment (DOKU_SECRETS_*, DOKU_SECRETS_CONFIG) with an explicit store:
values = doku_secrets.load("/k3s", store="phase")  # {"K3S_TOKEN": "..."}; {} for an empty path
names = doku_secrets.list_keys("/k3s", store="phase")  # ["K3S_TOKEN"]

# A child process with the secrets of these paths in its environment; extra kwargs go to subprocess.run.
result = doku_secrets.run(["/hypervisor", "/k3s"], ["tofu", "plan"], store="phase", check=True)

doku_secrets.set_secret("/headlamp", "HEADLAMP_ADMIN_TOKEN", token, store="phase")
doku_secrets.set_secrets("/headlamp", {"A_KEY": "...", "B_KEY": "..."}, store="phase")

# Or an explicit configuration, independent of the environment:
config = load_config("secrets.toml", environ={}, store="phase")
reports = doku_secrets.verify(compare_recovery=True, config=config)  # [PathReport(path, keys, ...)]
counts = doku_secrets.recovery_export(config=config)  # {"/k3s": 1, ...}
```

Also available: `secret_env(paths)` (the merged secrets) and `child_env(paths)` (current environment plus those
secrets), for callers that start processes themselves.

Errors are subclasses of `SecretsError` (each has `exit_code`): `ConfigError`, `StoreNotSelectedError`,
`InvalidPathError`, `InvalidKeyError`, `ForbiddenKeyError`, `StoreCommandError`, `EmptyPathError`,
`PathNotInBundleError`, `ReadOnlyStoreError`, `VerificationError` (with `.keys`). Messages name stores, paths, valid
key names and files, never values; an invalid key name is counted, not shown, since it may be a misplaced value.

## Security notes

- **No default, no fallback.** A missing or unknown store is a refusal, and a failing store is an error; the other
  store is never consulted. Switching to `recovery` is a deliberate operator action.
- **Values stay out of argument lists.** Phase receives new keys through a temporary file (mode 0600 in a private
  0700 directory, removed afterwards) and updates through standard input; age receives the bundle on standard
  input. The child of `run` gets the values in its environment only — its argv is exactly the command given.
- **Values stay out of output.** Commands print paths, counts and key names. The output of a failed `phase` or
  `age` command is withheld, because it may contain values; exceptions are raised without chained context.
- **No loader or interpreter variables.** `run` refuses a path that holds `LD_PRELOAD`, `LD_LIBRARY_PATH`,
  `LD_AUDIT`, `DYLD_INSERT_LIBRARIES`, `DYLD_LIBRARY_PATH`, `PYTHONPATH`, `PYTHONHOME`, `PYTHONSTARTUP`, `PATH`,
  `BASH_ENV` or `ENV` (`FORBIDDEN_ENV_KEYS`), naming the key, so a stored entry cannot change what code the child
  loads. `load` and `list-keys` still show such keys, so they can be found and removed.
- **The child's environment is readable** by the same user (for example through `/proc/<pid>/environ`) and is
  inherited by the child's own children. Give `run` only the paths the command needs.
- **age identity custody.** The recipients file is public; the identity opens every bootstrap secret and must be
  kept outside the infrastructure it protects (ADR-004). The bundle is written with mode 0600.
- **Comparisons** of values use `hmac.compare_digest`.

## Development

```sh
python -m venv .venv && .venv/bin/pip install -e '.[test]'
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest -q          # offline: fake `phase` and `age` executables on PATH
.venv/bin/python -m build
```

CI (`.forgejo/workflows/ci.yml`) runs these on pull requests and pushes to `main`, then `twine check --strict`.
Pushing a tag `vX.Y.Z` runs `.forgejo/workflows/release.yml`. It fails unless the publishing secrets are set,
the tagged commit is on `origin/main` and the tag equals `v` + `__version__`. Then it tests, builds and uploads
with the `PACKAGE_PUBLISH_USER` / `PACKAGE_PUBLISH_TOKEN` Actions secrets. Only the upload step sees them, and
it runs twine from a separate venv installed with `--require-hashes` from `.forgejo/requirements/upload.txt`
(regenerate it with the command at the top of `upload.in`). Actions are pinned to commit SHAs. A version cannot
be uploaded twice.

## Licence

MIT — see [LICENSE](https://git.doku-lab.net/doku-automation/doku-secrets-sdk/src/tag/v0.1.0/LICENSE).

## Documentation of this release

- [AGENTS.md — doku-secrets-sdk](/repositories/doku-secrets-sdk/agents) (`AGENTS.md`)
- [Changelog](/repositories/doku-secrets-sdk/changelog) (`CHANGELOG.md`)
