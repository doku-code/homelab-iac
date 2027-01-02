---
title: homelab-iac
description: ''
published: true
tags: []
editor: markdown
---

# homelab-iac

> **Source:** Homelab/homelab-iac · commit [f8fac9863db1](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f8fac9863db1d85688ca9bee58454b9605b96961/README.md) · `README.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/README.md)

Infrastructure as Code for DokuLab, a self-hosted homelab rebuilt in place into a reproducible platform: the
running infrastructure provisions its replacement, one service at a time, with validation and a rollback path.

What it manages today, each concern with one owner ([platform architecture](/docs/architecture/platform)):

- **Proxmox cluster `doku-lab`** (four nodes): guests are OpenTofu roots under [`terraform/stacks/`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/terraform/stacks/)
  (`bpg/proxmox`); a few older roots still run Terraform until they are migrated
  ([ADR-003](/docs/decisions/adr-003-opentofu-for-new-infrastructure)).
- **Physical hosts** are installed over the network with the official Proxmox VE installer, after a read-only discovery
  and one approval per machine ([procedure](/docs/guides/network-provisioning)).
- **Ansible** ([`ansible/`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/)) configures the guests: operating system, users, SSH, runners, prerequisites.
- **k3s and Argo CD** run the applications ([`services/argocd/apps/`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/argocd/apps/)); what must survive
  the cluster's outage runs on its own guest outside it
  ([ADR-020](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k)).
- **Forgejo** holds this repository and runs its CI; **Windmill** runs forms and schedules that call versioned
  scripts ([`windmill/`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/windmill/)).
- **Secrets** live in Phase, read through [`scripts/secrets.py`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/scripts/secrets.py); nothing secret is ever
  committed ([ADR-004](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap)).
- **NetBox** is the inventory, **Authentik** the single sign-on, each declared from Git
  ([ADR-016](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f),
  [ADR-017](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in)).

Infrastructure is applied from the operator's workstation, through Make targets that each need their own approval
variable. Validation CI holds no infrastructure credential; the separate deployment runner can apply one disposable
test root, after an approval.

## Start here

| Need | Document |
|------|----------|
| What exists now, where the state lives, the current work | [handoff](/docs/handoff) |
| Vision, strategy and decisions taken | [project overview](/docs/project-overview) |
| Layers, owners and the target layout | [platform architecture](/docs/architecture/platform) |
| What runs where: one map per question | [home](/docs/home) and the [maps](/docs/hubs) |
| How to do something | [guides](/docs/guides) (adding a service: [checklist](/docs/guides/adding-a-service)) |
| Why it is so | [decision records](/docs/decisions) |
| The DokuLab SDK repositories and their releases | [program and registry](/docs/architecture/dokulab-program) |

Agent instructions: [AGENTS.md](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/AGENTS.md), and [CLAUDE.md](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/CLAUDE.md) for Claude Code. Task records and
milestones are kept in [`tasks/`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/) and [`milestones/`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/); their work state is in OpenProject
([ADR-027](/docs/decisions/adr-027-openproject-community-edition-replaces-plane-as-the-operatio)).

## Set up a workstation

```bash
make setup-controller
.venv/bin/python -m pip install -r requirements-agents.txt
.venv/bin/harness status
```

`make setup-controller` creates `.venv` with Ansible and the controller's tools, installs the DokuLab Python
packages pinned by hash in [`requirements-doku.txt`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/requirements-doku.txt) (each a release file of the SDK's public
repository, by its URL; no token needed) and, through `make collections`, the DokuLab Ansible collection
`doku.infra` pinned by checksum in [`ansible/requirements.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/ansible/requirements.yml). The second line installs
the agent harness vendored in [`tools/agent-harness`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tools/agent-harness/); the third shows the active milestones,
the open tasks and the verification commands.

## Validate a change

Planning, validation and read-only inspection need no approval. Before a change is merged:

```bash
git diff --check
.venv/bin/harness check
.venv/bin/python scripts/check-quality.py
scripts/merge-gate.sh . HEAD
```

`scripts/merge-gate.sh . HEAD` runs every step of the CI workflows ([`validate.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/.forgejo/workflows/validate.yml),
[`harness-docs-validate.yml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/.forgejo/workflows/harness-docs-validate.yml)) on that one commit in a clean checkout.
Each area has its own offline check as well (`make wiki-check`, `make edge-check`, …; the list is in
[`harness.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/harness.yaml)). After changing what a map shows, run `make docs-maps` and commit the result.
OpenTofu roots: `fmt` and `validate` with the backend disabled, `plan` where credentials exist; Ansible:
`--syntax-check`, then `--check --diff`. CI runs only for `main` on the project's own runner and never for a pull
request.

## Documentation

Git is the source of every document: [`docs/`](/docs) in this repository, each SDK's own README and `docs/` in
its repository ([ADR-029](/docs/decisions/adr-029-git-and-forgejo-hold-the-documentation-wiki-js-is-its-one-po)).
Every document here is readable on Forgejo as it stands.

The Wiki.js portal <https://wiki.doku-lab.net> (LAN only, signed-in readers) shows the same documents with
navigation by audience and topic; it is generated from Git by [`scripts/wiki-export.py`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/scripts/wiki-export.py)
on every change of `main` and is never edited by hand ([guide](/docs/guides/wiki)). The Wiki tab of this
repository is set to lead there ([`services/forgejo/external-wiki.yaml`](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/services/forgejo/external-wiki.yaml)). Nothing needs the portal: recovery reads the documents from Git.

## Licence

This repository is public, but no licence granted yet: all rights are reserved until the operator chooses one.
