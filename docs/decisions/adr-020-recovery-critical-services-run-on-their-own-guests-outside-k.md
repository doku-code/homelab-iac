---
title: 'ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair'
description: Phase, observability, Forgejo, Authentik and Vaultwarden move to one guest each on Proxmox; an edge proxy pair with a shared address fronts every name outside k3s; Traefik in k3s keeps the names of k3s applications. Narrows ADR-011.
published: true
tags:
- decision
- accepted
- recovery
- edge
- proxmox
- k3s
editor: markdown
date: '2026-12-01T00:00:00.000Z'
dateCreated: '2026-12-01T00:00:00.000Z'
---

# ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair

> **ID:** ADR-020 · **Type:** decision · **Status:** accepted · **Updated:** 2026-12-01 · **Source:** Homelab/homelab-iac · commit [89e86ce041bb](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/89e86ce041bbd0d1cebc56acce8a6c6ddbb1487b/docs/decisions/ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md) · `docs/decisions/ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md)
>
> **Related:** [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s) · [ADR-017: Authentik is the single sign-on of the platform, declared in Git, never a bootstrap dependency](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in) · [ADR-019 — Cilium is the pod network of the k3s cluster: native routing, kube-proxy replaced, installed by the k3s role](/docs/decisions/adr-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing) · [TASK-042 — Edge proxy pair outside k3s: infra-edge-01 and infra-edge-02 with a shared address](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-042-edge-proxy-pair-outside-k3s-infra-edge-01-and-infra-edge-02.md) · [M015 — Recovery-critical services outside k3s](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M015-recovery-critical-services-outside-k3s.md) · [M012 — Backups and finalization](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M012-backups-and-finalization.md)

## Context

[ADR-011](/docs/decisions/adr-011-k3s-first-argocd-headlamp) put every application on k3s. On 2026-12-01 the cluster was
stopped for a few minutes to change its pod network ([ADR-019](/docs/decisions/adr-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing)),
and everything needed to repair it went away with it: the secret store, the dashboards and alerts, single
sign-on, and the front door of every published name, including the ones whose backend is not in k3s (Forgejo,
the Proxmox hosts, TrueNAS, pfSense, Home Assistant, the media guests: 21 names in `services/ingress` and
`services/media`). PostgreSQL already runs outside the cluster for the same reason
([ADR-015](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s)). The operator asked on 2026-12-01 to move
the recovery-critical services out, one guest each.

## Decision

Accepted by the operator on 2026-12-01, with the edge topology below (their second option: "2 proxies … just
like the dns ones").

1. **A service that is needed to repair the cluster, or that must survive its outage, runs on its own Proxmox
   guest**, created by an OpenTofu root and configured by Ansible from this repository. k3s and Argo CD keep the
   applications that are not needed for recovery (Argo CD itself, Headlamp, Homepage, NetBox, Windmill, the
   wiki, Hubble) and the collectors that ship metrics and logs.

   | Guest | Kind | Runs | Today |
   | --- | --- | --- | --- |
   | `infra-edge-01`, `infra-edge-02` | LXC, two Proxmox nodes | reverse proxy for every name outside k3s | Traefik in k3s |
   | `mgmt-secrets-01` | VM, Compose | Phase | k3s |
   | `infra-observability-01` | VM | VictoriaMetrics, vmalert, Alertmanager, Loki, Grafana | k3s, volumes on `k3s-server-01` |
   | `mgmt-git-01` | LXC | Forgejo | TrueNAS app |
   | `infra-identity-01` | VM, Compose | Authentik | k3s |
   | `mgmt-vault-01` | LXC | Vaultwarden | k3s |

   One LXC per service stays the rule; a VM with Compose is the exception for a service its publisher ships as
   several containers (Phase, Authentik). Databases stay on the shared PostgreSQL.
2. **Names follow `<zone>-<role>-<nn>`** (`mgmt-` for what administers the platform, `infra-` for what the
   platform runs on) for new guests. Existing guests (`pg-0x`, `dns-0x`, the runners, `storage-01`) keep their
   names until they are rebuilt for another reason: a rename changes Patroni member names, host keys and
   inventory for no gain.
3. **Every name has exactly one front door, all the time.** A name whose backend is in k3s resolves to the
   cluster's shared address and Traefik, as today. A name whose backend is outside k3s resolves to the edge
   pair. Neither proxy is the other's fallback and neither forwards to the other, so an outage of one side
   takes only its own names. A name follows its hard dependency: one whose access check is Authentik's stays
   with Authentik.
4. **The edge is a pair with a shared address**, on two Proxmox nodes, moved by keepalived: the pattern
   `dns-01`/`dns-02` already use. A browser has one address per name and does not fail over by itself the way
   a resolver list does, so the shared address is what makes the second proxy useful. The proxy holds no state:
   its routes come from Git, each instance obtains the wildcard certificate itself (DNS-01), and the Authentik
   check for interfaces without a login of their own becomes a forward-auth call from the edge. One address,
   one active container: sharing the load between the two (a second address, both in DNS) is possible later
   without a redesign and buys nothing at this traffic; what keeps the standby honest is that both are probed
   and alerted on separately.
5. **DNS stays on `dns-01`/`dns-02`**, separate from the edge: a mistake in a route must not take name
   resolution with it.
6. **Order:** edge pair, Phase, observability, Forgejo, Authentik, Vaultwarden. Each move follows the rolling
   rebuild ([ADR-001](/docs/decisions/adr-001-rolling-infrastructure-rebuild)): the new guest is validated beside the old
   deployment, the name is switched, the old one is removed last.

## Alternatives considered

- **Everything stays in k3s, recovery through the bundle of bootstrap secrets** — what exists; it covers the
  secrets but not the dashboards, the sign-in or the front door, and it is a path used only in an outage.
- **Edge proxy as a fallback for Traefik** — a path that carries traffic only when the cluster is down is never
  exercised, and switching to it means changing DNS answers in the middle of the outage.
- **Edge proxy in front of everything, forwarding k3s names to Traefik** — one front door and one certificate,
  but two hops for every k3s application, the client address is lost without the PROXY protocol on both sides,
  and the cluster's applications start depending on the edge.
- **One edge guest** — every name outside k3s would go down with one Proxmox node or one maintenance; the pair
  costs two small containers because there is no data to replicate.
- **The proxy on the DNS guests** — two guests fewer, but DNS and routing would share a fate and a change window.

## Consequences

- ADR-011 is narrowed, not replaced: k3s remains the default for applications; this record lists the exceptions
  and the test for a new one (needed to repair the cluster, or must survive it).
- These services are no longer delivered by Argo CD: Ansible deploys them, with a Make target, an offline test
  and a verification command per root, like the PostgreSQL, DNS and media guests.
- Guests that hold the only copy of their data (Forgejo, the observability history, Vaultwarden's attachments)
  make the missing backups ([ADR-012](/docs/decisions/adr-012-external-nvme-storage-truenas-backups), M012) more pressing:
  no such guest replaces the current deployment before its data has a second copy.
- VictoriaMetrics and Loki leave the disk they share with etcd on `k3s-server-01` (the etcd write latency
  measured in the [performance audit](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12)).
- More guests on `pve-management`: its network port (finding H1 of the same audit) is fixed first.
- Authentik's blueprints, the clients' secrets and the forward-auth middlewares need a new delivery path when
  Authentik moves ([ADR-017](/docs/decisions/adr-017-authentik-is-the-single-sign-on-of-the-platform-declared-in)); every
  service keeps its local administrator in the meantime, as now.
- Each step changes DNS answers and routes and creates guests: each needs the operator's approval for that
  operation.
