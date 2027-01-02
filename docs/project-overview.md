---
title: homelab-iac — project vision and overview
description: Vision, principles and ways of working of the homelab, and where the rest is written; read first.
published: true
tags:
- overview
- current
- vision
- rebuild
- status
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2026-11-12T00:00:00.000Z'
---

# homelab-iac — project vision and overview

> **ID:** DOC-project-overview · **Type:** overview · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [f8fac9863db1](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f8fac9863db1d85688ca9bee58454b9605b96961/docs/project-overview.md) · `docs/project-overview.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/project-overview.md)
>
> **Related:** [Platform architecture](/docs/architecture/platform) · [Current handoff and next steps](/docs/handoff) · [ADR-001: Rolling infrastructure rebuild](/docs/decisions/adr-001-rolling-infrastructure-rebuild) · [ADR-030 — OpenProject owns the operational backlog after the cutover; Git keeps desired state, decisions and evidence](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g) · [ADR-036 — Bare-metal provisioning uses the official Proxmox network installer](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in) · [ADR-037 — Physical identity and hardware inventory in NetBox](/docs/decisions/adr-037-physical-identity-and-hardware-inventory-in-netbox)

This is the authoritative project vision (briefings of 2026-11-12 and 2026-11-14). Architecture details live
in [ARCH-platform](/docs/architecture/platform); decisions in [docs/decisions/](/docs/decisions); work in
OpenProject. Other documents link here instead of repeating it.

## Purpose

`homelab-iac` is the central Infrastructure-as-Code repository of a personal homelab that is
being transformed from a manually maintained estate into a reproducible, automated platform.

**Vision:** the homelab is reproducible from version-controlled definitions, with automated
provisioning, OS configuration, application deployment, secrets, networking, monitoring, backup
and recovery, and no reliance on undocumented knowledge. Deploying a service becomes a mostly
automated operation:

1. select the service or component; 2. supply its configuration (eventually a Windmill form);
3. validate configuration and dependencies; 4. provision infrastructure; 5. configure the OS;
6. retrieve secrets; 7. deploy the application; 8. configure networking, DNS and HTTPS;
9. register monitoring and backups; 10. run health checks; 11. record the resulting state.

This is assembled progressively from mature open-source tools; no custom provisioning engine.

**From bare metal up, the same idea holds at each layer:** a physical machine is recognized, never assumed
([ADR-037](/docs/decisions/adr-037-physical-identity-and-hardware-inventory-in-netbox)); the vendor's installer puts
Proxmox on it from the network, once, after one explicit approval
([ADR-036](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in)); OpenTofu creates the guests,
Ansible configures them, k3s runs the applications. NetBox says what exists, Git says what should be, Phase keeps the
secrets. Our own code only joins these tools and keeps the safety rules between them.

**Strategy — rolling rebuild** ([ADR-001](/docs/decisions/adr-001-rolling-infrastructure-rebuild)):
the existing homelab builds the new one, the new one gradually replaces the old one, and freed
hardware joins the new environment. Per service: deploy a clean replacement, migrate data and
configuration, validate, prepare rollback, cut over, retire the old instance. An emptied machine
is reinstalled and joined. No step may require every machine at once or a full hardware duplicate;
minimal downtime, no data loss and a rollback path are mandatory.

## Scope

In scope: Proxmox hosts and guests (OpenTofu), OS configuration (Ansible), k3s and its applications
(Argo CD), Forgejo Actions and Windmill workflows, secret references, DNS/proxy, monitoring and backup
configuration, bootstrap and recovery runbooks.

Never in Git: secret values, OpenTofu/Terraform state, private tfvars, recovery keys. The repository is public.

### Principles

| Principle | Meaning here |
|-----------|--------------|
| Reproducibility | Rebuildable from Git + bootstrap credentials + state + off-host data backups; no unreproducible manual change |
| Idempotency | Re-running automation converges without duplicates or breakage |
| Separation of concerns | Hypervisor, provisioning, OS config, app config and orchestration stay separate layers ([ARCH-platform](/docs/architecture/platform#layers-and-owners)) |
| Minimal complexity | k3s for applications from the start; no HA claims, Ceph or extra services before the hardware and a real need exist |
| Security by design | Dedicated scoped identities, no plaintext secrets/state/keys in Git, protected CI logs, verified TLS |
| Independent recovery | A clean workstation with the repo, recovery keys and off-host backups can start recovery |
| Incremental delivery | Smallest useful change, tested, then the next; no oversized milestones |

### How it is built

Physical hosts are installed from the network with the official Proxmox VE installer. OpenTofu creates the guests and
Ansible configures them. k3s runs the applications, kept equal to Git by Argo CD. What is needed to repair k3s runs
outside it. Layers, hosts, owners and failure behaviour: [platform architecture](/docs/architecture/platform).

### Ways of working

- **Use what exists.** Assemble mature tools and the vendors' own mechanisms; write code only for what they do not do.
- **Seeing is not changing.** Discovery, approval and execution are separate steps, for a disk as for a service.
- **Replace, verify, then remove.** The old one runs until the new one is proven.
- **One owner per fact.** Git for desired state, NetBox for physical devices, Phase for secrets, OpenProject for work.
- **Public by default.** Code and generic guides are public; real identifiers and secrets never are.

### Where things stand

The cluster, k3s, PostgreSQL, Phase, Argo CD, NetBox, Authentik, the edge pair, monitoring and the backup server run.
Current work: installing the new physical hosts ([handoff](/docs/handoff)). The backlog is OpenProject
([ADR-030](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g)).

Still postponed: a shared OpenTofu state, an off-site copy of the backups, Ceph, network segmentation.

## Structure

| Path | Content |
|------|---------|
| `docs/architecture/platform.md` | The system on one page: hosts, layers, owners, outage effects, recovery order |
| `docs/decisions/` | Decision records ([map](/docs/hubs/architecture-decisions)) |
| `docs/investigations/` | Legacy inventory, pve-management bootstrap readiness and plan |
| `milestones/`, `tasks/` | History of the work until the move to OpenProject ([ADR-030](/docs/decisions/adr-030-openproject-owns-the-operational-backlog-after-the-cutover-g)) |
| `docs/archive/codex-2026/` | Previous agent workflow, roadmap, tasks and runbooks — evidence only, not indexed |
| `terraform/`, `ansible/`, `services/`, `tools/`, `scripts/`, `tests/`, `Makefile` | The implementation. Some roots under `terraform/stacks/` describe guests that are gone ([ADR-007](/docs/decisions/adr-007-archive-legacy-workflow-keep-live-roots)) |

## Where to look

- The system today, its hosts and owners: [platform architecture](/docs/architecture/platform).
- Current work and operating facts: [handoff](/docs/handoff). Backlog: OpenProject.
- Installing a physical host: [network provisioning](/docs/guides/network-provisioning).
- Why something is the way it is: [decisions](/docs/hubs/architecture-decisions).
