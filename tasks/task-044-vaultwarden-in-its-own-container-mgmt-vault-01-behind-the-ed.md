---
title: 'TASK-044 — Vaultwarden in its own container: mgmt-vault-01 behind the edge pair'
description: 'The password manager leaves k3s: the pinned image under Podman in an unprivileged container, vault still in the shared PostgreSQL, served by the edge proxy pair (ADR-020).'
published: true
tags:
- task
- in-progress
- vaultwarden
- podman
- edge
- recovery
editor: markdown
date: '2026-12-04T00:00:00.000Z'
dateCreated: '2026-12-02T00:00:00.000Z'
---

# TASK-044 — Vaultwarden in its own container: mgmt-vault-01 behind the edge pair

> **ID:** TASK-044 · **Type:** task · **Status:** in-progress · **Updated:** 2026-12-04 · **Source:** Homelab/homelab-iac · commit [671a98bf787f](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/671a98bf787f1d17577fefcf2bce224a627f4c00/tasks/TASK-044-vaultwarden-in-its-own-container-mgmt-vault-01-behind-the-ed.md) · `tasks/TASK-044-vaultwarden-in-its-own-container-mgmt-vault-01-behind-the-ed.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-044-vaultwarden-in-its-own-container-mgmt-vault-01-behind-the-ed.md)
>
> **Related:** [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) · [TASK-042 — Edge proxy pair outside k3s: infra-edge-01 and infra-edge-02 with a shared address](/tasks/task-042-edge-proxy-pair-outside-k3s-infra-edge-01-and-infra-edge-02)

## Goal

The password manager answers while the k3s cluster is down
([ADR-020](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k),
[M015](/milestones/m015-recovery-critical-services-outside-k3s)).

## Context

- Operator's word, 2026-12-02: "move grafana, authentik and vaultwarden outside, vaultwarden's data is alrdy on
  postgresql anyway".
- What exists:

  | | |
  | --- | --- |
  | Container | `mgmt-vault-01`, CT 309, `192.168.0.31`, 1 core, 512 MiB, on `pve-compute`, unprivileged |
  | Service | `docker.io/vaultwarden/server:1.37.2`, the release k3s ran, under Podman as a systemd service (quadlet): user 1000, read-only root, no capability, the container's own network |
  | Data | the vault in database `vaultwarden` on the shared PostgreSQL; on the container's disk the sessions' signing key and the attachments (`/var/lib/vaultwarden`), copied from the k3s volume |
  | Name | `https://vault.doku-lab.net` on the edge (`192.168.0.21`), LAN only |

- A VM was not needed: Podman runs in an unprivileged Debian 13 container with nesting, first try.
- The 2 GiB volume of the k3s deployment was deleted on the operator's word on 2026-12-02, after one more
  comparison with the container's copy.

## Acceptance criteria

- [x] Container from an OpenTofu root, configured by one Ansible role; only the database password comes from outside Git.
- [x] Signing key and attachments carried over (same checksum), so sessions and devices stay signed in.
- [x] `vault.doku-lab.net` served by the edge from the container; the k3s deployment and its Argo CD application removed.
- [x] The container's firewall admits only the edge pair and the workstation.
- [x] Container in NetBox.
- [x] The old volume in k3s deleted on the operator's word (2026-12-02).
- [ ] The operator confirms a sign-in from a device.

## Verification

```
make vaultwarden-check && make edge-check && make dns-check
curl -s https://vault.doku-lab.net/alive
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| `terraform/stacks/vaultwarden/tests/vaultwarden.tftest.hcl` | container 309 at `.31`, unprivileged, own template copy, refusals | `make vaultwarden-check` | PASS 2026-12-02, 3 runs |
| `tests/vaultwarden.py` | pinned image, vault in PostgreSQL, registration off, no administration page, unprivileged read-only service, password only in a root-only file, firewall, edge route, one deployment, Make guards | `make vaultwarden-check` | PASS 2026-12-02 |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Plan and apply | `Plan: 2 to add, 0 to change, 0 to destroy`; `Apply complete! Resources: 2 added`; host key pinned | `make vaultwarden-plan`, `vaultwarden-apply`, `vaultwarden-hostkeys` | 2026-12-02 |
| PostgreSQL admits the new guests | `.31/32` and `.54/31` added with a reload: `pg-01` leader, `pg-02` and `pg-03` streaming, no lag | `make postgresql-configure` | 2026-12-02 |
| Data | signing key: same SHA-256 in the pod and in the container; 2 files on both sides | `tar` through `kubectl exec` and `ssh` | 2026-12-02 |
| Configuration | `changed=10`, service active, `/alive` 200, 41 of 512 MiB used, no error in the journal | `make vaultwarden-configure` | 2026-12-02 |
| Same answers | `/` 200, `/alive` 200, `/api/config` and the pre-login API identical through the cluster and through the edge | `curl --resolve` | 2026-12-02 |
| Switch | `changed=4` on both resolvers; `/alive` 200 from `192.168.0.21`; Argo CD application, Deployment, Service, routes and Secret removed from k3s, the volume kept | `make dns-configure`, `kubectl` | 2026-12-02 |
| Old volume | operator's word 2026-12-02. SHA256 over the signing key and every attachment identical on the k3s volume and on `mgmt-vault-01` (`4bbb8e3e…a682`); then the claim, the namespace `vaultwarden`, the retained volume object and its directory on `storage-01` (`/srv/k3s/vaultwarden`, 244 KB) deleted | `kubectl delete`, `sha256sum`, `rm` on the export | 2026-12-02 |
| NetBox | `mgmt-vault-01` active with `192.168.0.31/24`; sync plan 0 to create, 0 to update | `make netbox-plan` | 2026-12-02 |
| Outage proof | `vault.doku-lab.net/alive` 200 through the edge with the three k3s servers stopped | `qm shutdown` of the three k3s servers 22:37-22:49 (M015) | 2026-12-02 |

## Completion summary

Remaining: the operator confirms a sign-in from a device.
