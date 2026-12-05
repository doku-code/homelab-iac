---
title: homelab-iac
description: ''
published: true
tags: []
editor: markdown
---

# homelab-iac

> **Source:** Homelab/homelab-iac · commit [659621436b4c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/659621436b4c6d26d82a7af4b2f0125b6b171bc8/README.md) · `README.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/README.md)

Infrastructure as Code for a self-hosted homelab that is being rebuilt into a reproducible,
automated platform: OpenTofu provisions Proxmox guests, Ansible configures them, Docker Compose
runs services, Forgejo holds the source of truth and runs CI, and Windmill provides forms and
schedules that trigger the same versioned workflows.

The rebuild is **rolling**: the running homelab provisions its replacement, services move one at
a time with validation and rollback, and emptied machines are reinstalled and joined. The first
new node, `pve-management`, is a standalone bootstrap and recovery host.

## Start here

| Need | Document |
|------|----------|
| What runs where, what deploys what: the maps | [docs/home.md](/docs/home), [docs/hubs/](/docs/hubs) |
| Vision, strategy, repository map | [docs/project-overview.md](/docs/project-overview) |
| Target architecture and layer ownership | [docs/architecture/platform.md](/docs/architecture/platform) |
| Decisions | [docs/decisions/](/docs/decisions) |
| Roadmap and progress | [docs/dashboard.md](/docs/dashboard), [milestones/](/milestones), [tasks/](/tasks) |
| What exists today (legacy, unverified) | [docs/investigations/legacy-inventory.md](/docs/investigations/legacy-inventory) |
| Previous workflow, runbooks and evidence | [docs/archive/codex-2026/](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/archive/codex-2026/README.md) |

Agent instructions: [AGENTS.md](/agents) (Codex and others), [CLAUDE.md](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/CLAUDE.md) (Claude Code).

## Controller setup

```bash
make setup-controller
```

`make setup-controller` ends with `make collections`, which installs DokuLab's own Ansible collection
`doku.infra` (roles `headless_baseline`, `guest_base`, `nfs_server`; source
[doku-automation/doku-ansible-collection](https://git.doku-lab.net/doku-automation/doku-ansible-collection), public).
The pin is `ansible/requirements.yml`: the release asset's URL, its version, its SHA-256 and the SHA-256 of
its `FILES.json`. The target downloads the asset once into `.local/collections/` (no credential), refuses it
unless its SHA-256 equals the pin, installs it from that verified file into `ansible/collections/`
(git-ignored, replacing whatever was there), which `ansible.cfg`'s `collections_path` searches first, and
checks the installed `FILES.json`. Every live target that runs a playbook using `doku.infra` reruns it after
its approval gates. Never install that file with `ansible-galaxy collection install -r`, which skips the
check. Third-party collections (`collections/requirements.yml`) are installed into `~/.ansible/collections`,
named explicitly, so that `ansible/collections` holds only verified DokuLab releases. To upgrade: read the
release's `CHANGELOG.md` and its README's "homelab-iac adoption" table, change URL, `version`, `sha256` and
`files_sha256` together (the digest from the release's verify job, checked again after your own download
with `sha256sum`; `tar -xOzf <asset> FILES.json | sha256sum` for the second), run `make collections` and
`.venv/bin/python tests/collection-adoption.py`, then `--check --diff` against the hosts before the first
real run.

```bash
.venv/bin/python -m pip install -r requirements-agents.txt
```

```bash
.venv/bin/harness status
```

`make setup-controller` also installs the DokuLab packages listed in `requirements-doku.txt` (today
`doku-secrets`, the secret-store client; `doku-netbox`, the NetBox reconciliation that `scripts/netbox-sync.py` runs
on; and `doku-plane`, the Plane sync of the program tasks) from the `doku-automation` Forgejo package registry, which
allows anonymous reads, so no token is needed. They are pinned to an exact version and to the sha256 of the published
wheel and sdist, and installed with `--isolated --require-hashes --no-deps --only-binary :all:`: a file that differs
from the release is refused, no `pip.conf` or `PIP_*` variable can add an index, and nothing is built from source.
The registry is the only index in that file (`--index-url`; `tests/doku-packages.py` checks all of this, in CI too).
Never install a `doku-*` package with `--extra-index-url` or from
`requirements-controller.txt`: pip takes the highest version from every index it is given, including a name squatted
on pypi.org. To upgrade, change the version, copy both hashes from the registry's simple page
(`…/api/packages/doku-automation/pypi/simple/doku-secrets/`), check them against the release, and run
`make setup-controller` and `make phase-check`. Renovate leaves that file alone (`renovate.json`). The Make targets
that call the `doku-secrets` command itself read `doku-secrets.toml` and the same `.local/secret-store`.

Secrets are never committed. Infisical supplies runtime secrets today; Phase and SOPS + age are
the target ([ADR-004](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap)).

## Legacy implementation

`terraform/stacks/`, `ansible/`, `services/`, `gitops/`, `scripts/`, `tests/` and the `Makefile`
still manage live resources and keep working as before; several Terraform roots hold their only
state as local files beside the code. They are migrated or retired service by service
([ADR-007](/docs/decisions/adr-007-archive-legacy-workflow-keep-live-roots)).
