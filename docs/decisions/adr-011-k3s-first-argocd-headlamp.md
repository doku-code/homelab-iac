---
title: 'ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration'
description: New applications run on k3s (OpenTofu VMs, Ansible bootstrap, embedded etcd); Argo CD reconciles them from Forgejo; Headlamp is the Kubernetes UI; Windmill automates workflows. Supersedes ADR-006.
published: true
tags:
- decision
- accepted
- kubernetes
- k3s
- argocd
- headlamp
- windmill
editor: markdown
date: '2026-11-14T00:00:00.000Z'
dateCreated: '2026-11-14T00:00:00.000Z'
---

# ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration

> **ID:** ADR-011 · **Type:** decision · **Status:** accepted · **Updated:** 2026-11-14 · **Source:** Homelab/homelab-iac · commit [002a65a6d044](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/002a65a6d044d9e90cb99c93606b84e11dd82acc/docs/decisions/ADR-011-k3s-first-argocd-headlamp.md) · `docs/decisions/ADR-011-k3s-first-argocd-headlamp.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-011-k3s-first-argocd-headlamp.md)
>
> **Related:** [Target homelab platform architecture](/docs/architecture/platform) · [ADR-005: Windmill over a versioned service catalog](/docs/decisions/adr-005-windmill-service-catalog) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [ADR-014: Dedicated Forgejo deployment runner](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner) · [M004 — k3s bootstrap](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M004-k3s-bootstrap.md) · [M005 — Headlamp](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M005-headlamp.md) · [M009 — Argo CD and Windmill](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M009-argocd-windmill.md)

## Context

ADR-006 chose Docker Compose first and Kubernetes later. The operator has confirmed k3s as the
application platform from the beginning of the new infrastructure.

## Decision

- **k3s** runs new applications. Its VMs are created with OpenTofu and configured with Ansible. The
  first cluster may be a single server; the datastore direction is **embedded etcd**, configured so
  servers can be added later. The cluster never depends on a database hosted inside itself.
  Initial availability (single node) and the later HA design (more servers spread over Proxmox hosts,
  topology constraints) are documented separately in M004 and M011.
- **Headlamp** (kubernetes-sigs/headlamp, official Helm chart) is deployed right after the bootstrap as
  the graphical administration and troubleshooting UI: nodes, workloads, PVC/PV/StorageClasses, events,
  logs. Kubernetes RBAC-based authentication, reachable only from trusted administration networks;
  `kubectl` keeps working without it.
- **Argo CD** reconciles Kubernetes applications and platform manifests from Forgejo once operational.
- **Windmill** runs operational workflows and schedules and may trigger Forgejo workflows; it does not
  duplicate OpenTofu, Ansible or Argo CD ([ADR-005](/docs/decisions/adr-005-windmill-service-catalog)).
- The **dedicated Forgejo runner** executes approved deployment jobs ([ADR-014](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner)).
- Docker Compose remains for bootstrap services and documented compatibility exceptions only.
  Flux (legacy Stage A) is not the target.

## Consequences

- Responsibilities: Headlamp inspects and administers, Argo CD reconciles from Git, Windmill automates
  workflows, the runner executes approved jobs.
- Persistent application data does not live on k3s VM disks (ADR-012).
