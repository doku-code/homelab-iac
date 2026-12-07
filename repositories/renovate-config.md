---
title: renovate-config
description: ''
published: true
tags: []
editor: markdown
---

# renovate-config

> **Source:** doku-platform/renovate-config · commit [ced0678ff0ea](https://git.doku-lab.net/doku-platform/renovate-config/src/commit/ced0678ff0eaae510b3a960abbc9efce2b23d554/README.md) · `README.md` · [on v1.1.0](https://git.doku-lab.net/doku-platform/renovate-config/src/tag/v1.1.0/README.md)

Shared Renovate presets for DokuLab repositories, and the list of repositories Renovate serves.

Renovate itself runs as a CronJob in the homelab's k3s cluster, deployed from `Homelab/homelab-iac`
(`services/renovate/`, Renovate 45.14.1). It opens pull requests; it never merges. A person reviews and merges
every update.

## Presets

| Preset | Use it as | What it sets |
|---|---|---|
| [`default.json`](https://git.doku-lab.net/doku-platform/renovate-config/src/tag/v1.1.0/default.json) | `local>doku-platform/renovate-config` | `config:best-practices` (digest pinning of images and actions, config migration, weekly lock file maintenance), Dependency Dashboard, Conventional Commit messages; no automerge (`automerge` and `platformAutomerge` off); exact pins (`rangeStrategy: pin`); label `dependencies`; at most 2 pull requests an hour and 5 open; releases at least 3 days old (not for digest and pin updates, which have no release of their own); weekly schedule, Monday before 06:00 `America/Toronto`, lock file maintenance in the same window; `doku-*` Python packages looked up only in the `doku-automation` registry on Forgejo, never on pypi.org (dependency confusion) |
| [`python-sdk.json`](https://git.doku-lab.net/doku-platform/renovate-config/src/tag/v1.1.0/python-sdk.json) | `local>doku-platform/renovate-config:python-sdk` | The defaults, plus for Python libraries: ranges in `[project]` dependencies, optional dependencies, `build-system.requires` and `requires-python` are widened, never pinned (a published library must stay installable beside other packages); development dependency groups and Forgejo Actions each in one pull request; our own `doku-*` packages without waiting period |

Repository-specific rules belong in the repository's own `renovate.json`, after the preset in `extends`.
Consumers pin a tag (`local>doku-platform/renovate-config#v1.1.0`, `…:python-sdk#v1.1.0`), so a preset change reaches them
only through a new tag and a reviewed change of that reference. In v1.0.0 the library rule matched only the `pep621`
manager, while Renovate extracts these `pyproject.toml` files with the `poetry` manager; v1.1.0 matches the file.

## Onboarded repositories

The list Renovate runs on is `repositories` in homelab-iac's `services/renovate/config.js`; this table mirrors it.

| Repository | Preset |
|---|---|
| `Homelab/homelab-iac` | `local>doku-platform/renovate-config#v1.1.0` plus its own rules (OpenTofu registry, legacy Terraform roots disabled, Argo CD applications, annotated Ansible pins) |
| `doku-automation/doku-secrets-sdk` | `local>doku-platform/renovate-config:python-sdk#v1.1.0` |
| `doku-automation/doku-netbox-sdk` | `local>doku-platform/renovate-config:python-sdk#v1.1.0` |
| `doku-automation/doku-plane-sdk` | `local>doku-platform/renovate-config:python-sdk#v1.1.0` plus nh3/lxml disabled (they follow Plane's pins) |
| `doku-platform/renovate-config` | `local>doku-platform/renovate-config` ([`renovate.json`](https://git.doku-lab.net/doku-platform/renovate-config/src/tag/v1.1.0/renovate.json)) |

To onboard a repository: give the bot `doku-renovate` write access, add the repository to `config.js` in
homelab-iac and to the table above, then merge the onboarding pull request Renovate opens (it proposes a
`renovate.json` extending the default preset; a Python SDK changes it to `:python-sdk` in that pull request). Without a merged configuration Renovate leaves the repository
alone (`requireConfig: required`).

## Validation

```sh
./validate.sh
```

Runs `renovate-config-validator --strict --no-global` of the Renovate version pinned in `validate.sh` (45.14.1, the CronJob's version; Renovate updates the pin through this repository's own `renovate.json`) on every JSON file here (needs Node.js
and the npm registry, no Forgejo access). It checks option names and values; it does not resolve the `local>`
presets, which only Renovate on Forgejo can.
