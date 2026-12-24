---
title: DokuLab documentation
description: Portal of the DokuLab documentation, generated from Git
published: true
tags:
- index
- home
editor: markdown
---

# DokuLab documentation

> Generated from Git by `scripts/wiki-export.py`: export of Homelab/homelab-iac at [657080ca6eba](https://git.doku-lab.net/Homelab/homelab-iac/commit/657080ca6ebaa71ed3cfe40c0733053bb437bc60). Each repository owns its documentation: change it there, never here. Every page names its repository, commit and path.

## Using the platform

What runs, where it answers and how to sign in.

- [Service catalog](/docs/hubs/service-catalog): Every service of the platform: its site, where it runs, what signs people in and where its data lives.
- [Network and names](/docs/hubs/network-map): Which name answers where: the LAN's DNS answers, the shared addresses and the route behind each name.
- [Identity and secrets map](/docs/hubs/identity-and-secrets-map): Who signs in where and through what, and which secret-store path feeds which deployment.
- By topic: [Platform services](/domains/services) (55)

## Operating the platform

The current state, the procedures, backup and recovery, what to do when something fails.

- [Current handoff and next steps](/docs/handoff): Read first in a new session: what exists, where the state lives, how to work from agent-compute-01, what the operator still has to do.
- [Operations](/docs/hubs/operations): Day-to-day procedures: where the commands are, how to take a host down, what is known to be broken.
- [Infrastructure map](/docs/hubs/infrastructure-map): Hosts, guests and how they are wired: which machine runs what, with its size and address.
- [Deployment map](/docs/hubs/deployment-map): What deploys what: the OpenTofu root of each guest, the playbook that configures it and the Argo CD application of each service.
- [Backup and recovery](/docs/architecture/backup-and-recovery): Per service: data, backup mechanism, consistency, restore and its order, state, and whether a copy outside backup-pool is needed; the one-disk failure domain;…
- [Tracing a failed request](/docs/guides/tracing-a-failed-request): How every name is checked as a person meets it (TASK-104); from a time and a name to the access line, the Authentik event and the application's log; what is re…
- By topic: [Proxmox hosts and cluster](/domains/proxmox) (34) · [Networking and DNS](/domains/network) (17) · [TrueNAS and storage](/domains/storage) (19) · [Kubernetes and GitOps](/domains/kubernetes) (26) · [Databases and data services](/domains/data-services) (20) · [Garage object storage](/domains/garage) (16) · [Backup and recovery](/domains/recovery) (24) · [Forgejo and CI/CD](/domains/forgejo) (29) · [Procedures](/domains/procedures) (45) · [Troubleshooting](/domains/troubleshooting) (20) · [Security and access](/domains/security) (39)

## Developing the SDKs

The DokuLab repositories, their published releases and how the program builds them.

- [DokuLab engineering program](/docs/architecture/dokulab-program): Roadmap, repositories, package contracts, milestones, acceptance scenarios and the registry of actual repositories, packages, versions and consumers of the Dok…
- [CI/CD map](/docs/hubs/ci-cd-map): The Forgejo workflows, what starts them, which runner executes them and the checks they run.
- [Engineering orchestration](/docs/guides/engineering-orchestration): How the lead Claude Code session delegates, isolates and tracks work across repositories, how many agents run at once, what a worker may touch, and how a resum…
- By topic: [Work tracking and orchestration](/domains/plane) (29) · [SDK catalog and interfaces](/domains/sdk) (64)

| Repository | Published revision | Status | Documents |
|------------|--------------------|--------|-----------|
| [Homelab/homelab-iac](/repositories/homelab-iac) | main at [657080ca6eba](https://git.doku-lab.net/Homelab/homelab-iac/commit/657080ca6ebaa71ed3cfe40c0733053bb437bc60) | live, public | 172 |
| [doku-automation/doku-secrets-sdk](/repositories/doku-secrets-sdk) | v0.1.0 at [d161b01327a8](https://git.doku-lab.net/doku-automation/doku-secrets-sdk/commit/d161b01327a80a267cd848b18793260d1e4b0250) | public | 3 |
| [doku-automation/doku-netbox-sdk](/repositories/doku-netbox-sdk) | v0.2.1 at [9f332b17e268](https://git.doku-lab.net/doku-automation/doku-netbox-sdk/commit/9f332b17e26884ec4400ebae2d23bf175b356bf8) | public | 3 |
| [doku-platform/renovate-config](/repositories/renovate-config) | v1.1.0 at [ced0678ff0ea](https://git.doku-lab.net/doku-platform/renovate-config/commit/ced0678ff0eaae510b3a960abbc9efce2b23d554) | public | 1 |
| [doku-automation/doku-tofu-modules](/repositories/doku-tofu-modules) | v1.6.0 at [6951f412beaf](https://git.doku-lab.net/doku-automation/doku-tofu-modules/commit/6951f412beafdf0c1349eb0ced53c280383284d4) | public | 8 |
| [doku-automation/doku-ansible-collection](/repositories/doku-ansible-collection) | v0.2.0 at [564e51068237](https://git.doku-lab.net/doku-automation/doku-ansible-collection/commit/564e5106823730ea4cbc12ceb0dc5ca0fc299b05) | public | 8 |
| [doku-automation/doku-plane-sdk](/repositories/doku-plane-sdk) | v0.3.0 at [0ce9d769e79f](https://git.doku-lab.net/doku-automation/doku-plane-sdk/commit/0ce9d769e79fccb4d632541a0c7f3cbf095b77a0) | public, archived on Forgejo since 2026-12-09 (Plane decommissioned, TASK-126; the date as the lead recorded it in #833)… | 4 |

## Decisions

Why the platform is built the way it is: the decision records and the vision they serve.

- [Architecture decisions](/docs/hubs/architecture-decisions): Every decision record, its status and what it replaced.
- [homelab-iac — project vision and overview](/docs/project-overview): Authoritative vision, rolling-rebuild strategy, target stack and roadmap M000-M012, current status, confirmed decisions vs pending technical choices; read firs…
- By topic: [Decisions and contracts](/domains/decisions) (34)
- [Every decision record](/docs/decisions)

## Reference

Architecture, inventory, the maps and the external interfaces the platform uses.

- [Target homelab platform architecture](/docs/architecture/platform): Layers and owners of the rebuilt homelab: Proxmox cluster, k3s, Headlamp, external NVMe storage via CSI, PostgreSQL/Patroni, Phase, Argo CD, Windmill, runner;…
- [Infrastructure inventory](/docs/reference/infrastructure-inventory): Devices, cabling, networks, addresses and virtual machines of the homelab, generated from NetBox: change NetBox or services/netbox/inventory.yaml, not this pag…
- [homelab-iac](/docs/home): Entry page of the documentation: what the platform is, the cluster at a glance and the maps that answer one question each.
- [Architecture map](/docs/hubs/architecture-map): How the pieces fit: the layers from the hardware to the applications, and which tool owns which concern.
- [Dependency map](/docs/hubs/dependency-map): What needs what to run, the order in which the platform starts, and the order in which it was built.
- By topic: [Infrastructure architecture](/domains/architecture) (16)
- Maps: [Architecture map](/docs/hubs/architecture-map) · [Infrastructure map](/docs/hubs/infrastructure-map) · [Service catalog](/docs/hubs/service-catalog) · [Network and names](/docs/hubs/network-map) · [Deployment map](/docs/hubs/deployment-map) · [Dependency map](/docs/hubs/dependency-map) · [Identity and secrets map](/docs/hubs/identity-and-secrets-map) · [CI/CD map](/docs/hubs/ci-cd-map) · [Architecture decisions](/docs/hubs/architecture-decisions) · [Operations](/docs/hubs/operations) · [Development history](/docs/hubs/development-history)

## Kept in Git, not published here

Read them on Forgejo. The work state of tasks and milestones is OpenProject's (ADR-027).

- [Task records](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/)
- [Milestones](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/)
- [History records](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/history/)
- [Agent instructions](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/AGENTS.md)
- [Knowledge map](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/knowledge-map.md)
- [Dashboard](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/dashboard.md)
