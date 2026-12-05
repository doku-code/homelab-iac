---
id: ADR-026
title: Guests route internal names to the internal DNS servers only; a public resolver serves only other names
summary: "Proposed: a global systemd-resolved route-only domain for doku-lab.net, home.arpa and the LAN's reverse zone keeps internal names off a public resolver; the public entry stays for everything else."
type: decision
status: proposed
importance: 4
created: 2026-12-05
updated: 2026-12-05
tags: [decision, dns, reliability, observability]
component: platform
topics: [dns, systemd-resolved, resolver, guests]
related: [ADR-020, REF-systemd-resolved-257-server-switching-and-routing-domains, GUIDE-name-resolution-on-guests]
related_tasks: [TASK-091]
related_milestones: [M015]
supersedes: []
superseded_by: []
---

<!--
Architectural decision record.
Create when: a choice between viable alternatives shapes architecture or conventions.
Status vocabulary: proposed | accepted | superseded | rejected | deprecated.
Keep it short: a reader should understand the tradeoff in under two minutes.
-->

# ADR-026: guests route internal names to the internal DNS servers only

**Status: proposed** (TASK-091, 2026-12-05). The lead or the operator decides; the recommended option is implemented
behind one variable so that another is a small change.

A new record rather than an addition to [ADR-020](ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md):
ADR-020 decides where services run and how their names reach them; this decides how every guest resolves names,
including guests ADR-020 does not list (the disposable VMs, the runners), and it has its own alternatives.

## Context

On 2026-12-05 from 12:21 to 14:15 UTC eight services were reported down (`ServiceNotAnswering`) while all were up.
Their probes run on `infra-observability-01`, whose resolver list is `192.168.0.70 192.168.0.71 9.9.9.9` (the
default of its root). systemd-resolved had made the public entry its current server and stayed on it: internal names
then failed (wiki) or got their public address (git). Restarting systemd-resolved repaired it. What made the internal
servers miss a query is not established.

systemd-resolved 257 (Debian 13) asks one current server per scope, moves to the next entry after one timeout, a
`REFUSED` or a lost connection, and never moves back while the current one answers; `FallbackDNS=` is used only when
no server is configured at all ([reference](../reference/external/systemd-resolved-257-server-switching-and-routing-domains.md)).
The same list is the default of the observability, phase, authentik, edge and vaultwarden roots and of the
disposable-VM root; media and home-assistant list `192.168.0.20 9.9.9.9`. The public entry was meant to keep
package mirrors, ACME and image pulls working while both DNS guests are down. Facts per guest:
[name resolution on guests](../guides/name-resolution-on-guests.md).

## Options

| | (a) Internal servers only | (b) Internal names routed to the internal servers, public entry kept for the rest | (c) Local forwarding stub with ordered upstreams |
| --- | --- | --- | --- |
| How | the roots' lists without `9.9.9.9`; on running guests a global `DNS=` with `Domains=~.` (the root domain beats the link's default route) | `resolved.conf.d` drop-in: `DNS=192.168.0.20 192.168.0.70 192.168.0.71`, `Domains=~doku-lab.net ~home.arpa ~0.168.192.in-addr.arpa`; the link keeps its list | dnsmasq (`strict-order`) or unbound on each guest, systemd-resolved pointed at it |
| Internal names while one DNS guest is down | resolved by the other | resolved by the other (the routed list holds only internal servers) | resolved by the other |
| Internal name on a public resolver | never | never: the global scope's 2-label match excludes the link's scope, which is only a default route | never, if configured so |
| Both DNS guests down | nothing resolves: no package mirror, no ACME account endpoint, no image pull, no public name at all | internal names fail; public names still resolve through the link's public entry | as (a) or (b), depending on its upstreams |
| Can settle on the public resolver | — | for public names only, where its answer is the right one (they lose the LAN's block lists until a failure or restart moves it) | no |
| Change on running guests | drop-in (`Domains=~.`), roots later | one drop-in, one restart of systemd-resolved | a new package and service per guest, the stub listener moved |
| New dependency | none | none | a resolver daemon per guest, its updates and its failure modes |

Proof that (b) cannot settle on the public resolver for an internal name, from the v257.13 source: `dns_query_go`
asks only the scopes with the best `dns_scope_good_domain` score; the global scope scores 2 (`doku-lab.net` has two
labels) for `git.doku-lab.net`, the link scope that matches no domain scores `DNS_SCOPE_MAYBE` as a default route,
which is lower, so the link's list (with `9.9.9.9`) is never asked. The only way to tie is a link carrying an internal
domain itself; the role reads `resolvectl domain` and fails on such a guest.

## Decision

Proposed, not yet accepted.

**(b)**: internal names go to the internal DNS servers only, through a global route-only domain in a
systemd-resolved drop-in that Ansible writes (`ansible/roles/resolver_routing`); the public entry stays in the roots
and serves only names outside the LAN's zones.

1. The role runs in the playbook of every VM whose root lists a public resolver beside the internal pair
   (observability, phase, authentik, disposable VMs), right after the baseline, and alone through
   `make resolver-configure`. The roots are not changed: no initialization block changes, no guest is recreated.
2. Not on the DNS guests: they ask public resolvers only and must not depend on themselves or their peer (the role
   refuses the `dns` group).
3. Not on containers (edge pair, Vaultwarden, media): glibc asks `/etc/resolv.conf` in order on every lookup and keeps
   no current server; the edge pair needs the public entry for ACME and resolves no backend by name.
4. Every host with the Alloy agent probes its own resolver for `git.doku-lab.net` (a name with a public address too);
   `InternalNamesNotResolving` names the host when the answer is missing or not a LAN address.

Why not (a): it buys nothing for internal names over (b) and loses all public names, including the ACME and package
endpoints a repair needs, whenever both DNS guests are down. Why not (c): a daemon per guest to get what the routing
of the resolver already installed gives. Switching to (a) later: `resolver_routing_domains: ["."]` for the running
guests, then the roots' `dns_servers` defaults without `9.9.9.9` once their plans show an in-place update.

## Consequences

- An internal name never gets a public answer on these guests; public names keep working with both DNS guests down.
- A guest that cannot resolve internal names is reported as that, by name, apart from the services it probes.
- The roots still list `9.9.9.9`: a guest born from them runs the role in its first configuration; until then (between
  `apply` and `configure`) it has the old behaviour.
- Public names on these guests may stay on the public resolver after a failure, without the LAN's block lists: accepted.
