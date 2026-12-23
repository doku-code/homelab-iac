---
title: 'ADR-026: the VMs outside k3s list the internal DNS pair alone'
description: 'Proposed: the VMs outside k3s list the internal DNS pair alone on their link (networkd drop-in); Alertmanager keeps a public entry last. Both DNS guests down: they resolve nothing.'
published: true
tags:
- decision
- proposed
- dns
- reliability
- observability
editor: markdown
date: '2026-12-22T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# ADR-026: the VMs outside k3s list the internal DNS pair alone

> **ID:** ADR-026 · **Type:** decision · **Status:** proposed · **Updated:** 2026-12-22 · **Source:** Homelab/homelab-iac · commit [f71dc71a3c8b](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/f71dc71a3c8b0ed1fe410ba5a76eb4443e97bf38/docs/decisions/ADR-026-guests-route-internal-names-to-the-internal-dns-servers-only.md) · `docs/decisions/ADR-026-guests-route-internal-names-to-the-internal-dns-servers-only.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-026-guests-route-internal-names-to-the-internal-dns-servers-only.md)
>
> **Related:** [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [systemd-resolved 257 - server switching and routing domains](/docs/reference/external/systemd-resolved-257-server-switching-and-routing-domains) · [Name resolution on guests](/docs/guides/name-resolution-on-guests) · [TASK-091 — Guests keep resolving internal names: no public resolver beside the internal pair, and an alert when a guest cannot resolve one](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-091-guests-keep-resolving-internal-names-no-public-resolver-besi.md) · [M015 — Recovery-critical services outside k3s](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M015-recovery-critical-services-outside-k3s.md)

> Note of 2026-12-22 (#781): applied in part. The role `doku.infra.internal_resolvers` writes the internal pair on the VMs whose playbooks use it (six playbooks; a container without systemd-networkd is skipped and reported: [guide](/docs/guides/name-resolution-on-guests)). Formal acceptance by the operator not recorded.

**Status: proposed** (TASK-091, 2026-12-05; revised the same day after the live facts and the review). The lead
decided the redesign; the operator accepts or rejects this record.

A new record rather than an addition to [ADR-020](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k):
ADR-020 decides where services run and how their names reach them; this decides how guests resolve names, including
guests ADR-020 does not list (the disposable VMs), and it has its own alternatives.

## Context

On 2026-12-05 from 12:21 to 14:15 UTC eight services were reported down (`ServiceNotAnswering`) while all were up,
and again from 15:22 UTC, about an hour after systemd-resolved had been restarted. Their probes run on
`infra-observability-01`. Facts read on that VM by the lead:

- Its link `eth0` gets `DNS=192.168.0.70`, `DNS=192.168.0.71`, `DNS=9.9.9.9` and `Domains=doku-lab.net` from
  `/run/systemd/network/10-netplan-eth0.network`, which netplan generates from cloud-init's
  `/etc/netplan/50-cloud-init.yaml` (the root's `dns_servers` default). systemd 257.13. No drop-in existed.
- `resolvectl status` showed `Current DNS Server: 9.9.9.9`: internal names then fail (`wiki`) or get their public
  address (`git`).
- AdGuard Home's log on `dns-01` shows this client's queries answered, NOERROR, under 800 ms, around both switches.
- `/run/systemd/resolve/resolv.conf` (what Docker gives the containers when the host uses the stub) lists
  `192.168.0.70`, `192.168.0.71`, `9.9.9.9`, `search doku-lab.net`; Alertmanager's container asks Docker's embedded
  resolver (`127.0.0.11`), whose upstreams come from that file.

systemd-resolved 257 asks one current server per scope, moves to the next entry after one timeout, `REFUSED` or lost
connection, and never moves back while the current one answers; `FallbackDNS=` is used only when no server is
configured ([reference](/docs/reference/external/systemd-resolved-257-server-switching-and-routing-domains)). The
same list is the default of the observability, phase, authentik and disposable-VM roots (VMs) and of the edge and
vaultwarden roots (containers, glibc, no current server). Per-guest facts: [name resolution on guests](/docs/guides/name-resolution-on-guests).

## Options

| | (a) Internal pair only on the link | (b) Global route-only domain to the pair, public entry kept on the link | (c) Local forwarding stub with ordered upstreams |
| --- | --- | --- | --- |
| How | networkd drop-in for the netplan unit: `DNS=` (reset), `DNS=192.168.0.70`, `DNS=192.168.0.71`; `networkctl reload` | `resolved.conf.d`: `DNS=` the pair, `Domains=~doku-lab.net ~home.arpa ~0.168.192.in-addr.arpa` | dnsmasq (`strict-order`) or unbound on each guest |
| Internal name on a public resolver | never | **still possible**: the link's search domain `doku-lab.net` ties with the global `~doku-lab.net` (both 2 labels), so both scopes are asked and the first success wins, the public one included | never, if configured so |
| Public names | the pair (AdGuard forwards them) | both scopes in parallel: the global scope is always a default route as well | as configured |
| What containers get (uplink `resolv.conf`, first three entries) | `.70 .71`: no public entry | global servers first: `.20 .70 .71`, the public entry pushed out | the stub |
| Both DNS guests down | **nothing resolves** on these VMs or in their containers, except Alertmanager (own list) | internal names fail; public names on the host may resolve; containers resolve nothing | as (a) or (b) |
| Change on running guests | one drop-in, one `networkctl reload` | one drop-in, one restart | a package and a service per guest |
| New dependency | none | none | a resolver daemon per guest |

(b) fails both on the facts: no setting of systemd-resolved 257 can give a global route a better match than a link
search domain for the same domain without dropping that search domain, and resolved writes the global servers first
into the file the containers read (finding 1 of the review). A route-only domain with more labels (one per internal
name) would win the tie but would have to list every name and still pushes the public entry out of the containers' file.

## Decision

Proposed, not yet accepted.

**(a)**: the VMs outside k3s whose root lists a public resolver beside the internal pair (observability, phase,
authentik, the disposable VMs) get `192.168.0.70` and `192.168.0.71` as their link's only resolvers, through
`ansible/roles/internal_resolvers`: a drop-in in `/etc/systemd/network/<unit>.network.d/` for the netplan-generated
unit, found from the guest's own state, applied with `networkctl reload`. The search domain stays. The roots are not
changed and no guest is recreated.

1. **The pair, not the shared address**: `192.168.0.20` is held by one of the two, so it fails with that one and adds a
   timeout before the other is asked; the two members fail independently, which is what a list is for.
2. **The price, stated plainly**: with both DNS guests down these VMs and their containers resolve no name at all, public
   names included: no package update, no image pull, no ACME. Those can wait for the DNS pair. The handoff already
   records that internal names and package downloads fail on the rest of the LAN in that case.
3. **One consumer must keep working**: alert delivery. Alertmanager's container gets its own list
   `192.168.0.70, 192.168.0.71, 9.9.9.9` in its Compose definition (`dns:`), with `dns_opt: timeout:10`. Docker 26's
   embedded resolver asks its upstreams in order on every query, at most three, 4 s each, and keeps no current server
   (`libnetwork/resolver.go`, `forwardExtDNS`, v26.1.5): it cannot stick to the public one. No other service on these
   VMs needs a public name during a DNS outage (databases by address, Grafana's sign-in internal, no mail).
4. **Not on the DNS guests** (public resolvers only, they must not depend on themselves; the role refuses them by group
   and by address), **not on containers** (edge pair, Vaultwarden, media: glibc asks in order on every lookup, and the
   edge pair needs public names for ACME), **not on the k3s nodes and the other roots** (one entry, `192.168.0.20`).
5. Every host with the Alloy agent probes its own resolver for `git.doku-lab.net`; `InternalNamesNotResolving` names it.

Why not (c): a daemon per guest to get what removing one entry gives.

## Consequences

- An internal name never gets a public answer on these VMs; a guest stuck on one DNS member stays on an internal server.
- A DNS outage of both members silences everything on these VMs except alert delivery.
- The roots still list `9.9.9.9`: a guest between `apply` and its first configuration has the old list. Changing a root's
  default is an in-place update in bpg 0.112.0 but rebuilds the VM's cloud-init drive; it stays a later, separate change.
- The drop-in names the netplan unit (`10-netplan-<interface>.network`): if cloud-init renamed the interface's entry, the
  role (rerun) finds the new unit; until then the old list is back, and the probe fires only when the VM sticks.
