---
id: REF-systemd-resolved-257-server-switching-and-routing-domains
title: systemd-resolved 257 - server switching and routing domains
summary: "How systemd-resolved 257 (Debian 13) picks and switches DNS servers and routes a name to scopes: from the v257.13 man pages and source."
type: cli-reference
status: current
importance: 3
technology: systemd-resolved
version: 257.13 (Debian 13 package 257.13-1~deb13u1)
source: https://github.com/systemd/systemd/tree/v257.13/src/resolve and man/resolved.conf.xml, man/systemd-resolved.service.xml, man/systemd.network.xml at the same tag
source_authority: official
verified: 2026-12-05
created: 2026-12-05
updated: 2026-12-05
tags: [reference, external, cli, dns]
related: [ADR-026, GUIDE-name-resolution-on-guests]
related_tasks: [TASK-091]
related_milestones: [M015]
related_implementations: [ansible/roles/resolver_routing]
---

<!--
CLI reference: commands, flags and output formats of an external tool the project drives.
Label statements: [verified: source], [observed: project], [inferred], [unverified].
-->

# systemd-resolved 257 - server switching and routing domains

## Purpose

What decides which DNS server a guest's lookup goes to, read for [TASK-091](../../../tasks/TASK-091-guests-keep-resolving-internal-names-no-public-resolver-besi.md)
and [ADR-026](../../decisions/ADR-026-guests-route-internal-names-to-the-internal-dns-servers-only.md). Version: Debian 13 ships
`systemd-resolved 257.13-1~deb13u1` (packages.debian.org, trixie, 2026-12-05) [verified: Debian package page]. The
statements below come from tag `v257.13` of github.com/systemd/systemd; Debian's patches were not read [unverified:
that none of them touches these files].

## Server selection and switching

- Each scope (one per link with DNS servers, plus the global scope from `resolved.conf`) has a **current server**.
  A lookup goes to the current server only; the list is not asked in order per lookup [verified:
  `dns_transaction_pick_server` uses `dns_scope_get_dns_server`, `resolved-dns-transaction.c`].
- The current server moves to the **next entry of the list** when a transaction times out (packet lost), gets
  `REFUSED`, loses its TCP connection or cannot send; after the last entry it wraps to the first [verified:
  `dns_transaction_retry(t, true)` → `dns_scope_next_dns_server` → `link_next_dns_server` / `manager_next_dns_server`;
  `on_transaction_timeout`, the `DNS_RCODE_REFUSED` branch, `on_transaction_stream_error`].
- `SERVFAIL` is retried on the **same** server with a lower feature level, not a different one [verified: the
  `DNS_RCODE_SERVFAIL` branch calls `dns_transaction_retry(t, false)`].
- **Nothing moves the current server back to the first entry** while the current one answers: no timer, no health
  check of the earlier entries. It changes again only on a failure of the current server, a change of the list (the
  current server is unlinked) or a restart of the service [verified: the only callers of `link_set_dns_server` /
  `manager_set_dns_server` with a non-failure reason are list changes and the lazy first pick].
- A switch flushes the scope's cache (unless `StaleRetentionSec=` is set) [verified: `link_set_dns_server`,
  `manager_set_dns_server`].
- The UDP resend timeout is the constant `TRANSACTION_UDP_TIMEOUT_USEC` [verified: `transaction_get_resend_timeout`];
  its value was not read [unverified]. One lost reply is enough to switch.
- `FallbackDNS=` is used **only when no other DNS server is known** (no `DNS=`, no link servers): it is not a
  "use when the others fail" list [verified: resolved.conf(5) `FallbackDNS=`; `manager_get_dns_server`].

Consequence: a list "internal, internal, public" can settle on the public entry after one lost packet at each
internal entry (or one at the second after an earlier switch) and stay there while it answers.

## Routing a name to scopes

- For each name, every scope gets a match score: a matching routing domain (search domain or `~`route-only domain)
  scores by its number of labels; a scope that matches nothing is a candidate only as a **default route**, at a
  lower score (`DNS_SCOPE_MAYBE`); a reverse lookup inside a link's own subnet scores as a zero-label match on that
  link [verified: `dns_scope_good_domain`, `resolved-dns-scope.c`].
- The query goes **only to the scopes with the best score** [verified: `dns_query_go`, `resolved-dns-query.c`;
  systemd-resolved.service(8) "Protocols and Routing"]. Several scopes with the same best score are all asked; the
  first successful reply wins [verified: same man page section].
- The global scope's routing domains are `Domains=` of `resolved.conf` [verified: `dns_scope_get_search_domains`
  returns `manager->search_domains` for the global scope]. A global `~doku-lab.net` therefore scores 2 for
  `git.doku-lab.net`, against `DNS_SCOPE_MAYBE` for a link that is only a default route: the link's servers are not
  asked. A global `~.` scores 0, still above a default route: every name goes to the global servers only.
- A link that carries the same domain itself (a search domain from DHCP or cloud-init) ties with the global scope:
  both are asked and the first success wins [verified: as above]. Check with `resolvectl domain`.
- `/etc/hosts` is answered before any routing [verified: `dns_query_try_etc_hosts` first in `dns_query_go`].

## Commands

| Command | Purpose | Notes |
|---------|---------|-------|
| `resolvectl status` | global and per-link lists, **Current DNS Server**, domains, default route | read-only |
| `resolvectl domain` | routing domains: `Global: …` then `Link N (ifname): …` | read-only; parsed by `resolver_routing` |
| `resolvectl query --cache=no git.doku-lab.net` | one lookup through the routing, without the cache | read-only |
| `systemctl restart systemd-resolved` | re-read `resolved.conf.d/`, start again from each list's first server | lookups pause briefly |
| `networkctl` `DNS=` in a `.network` file | per-link list; an empty assignment clears earlier ones | systemd.network(5) [verified] |

## Usage example

```
# /etc/systemd/resolved.conf.d/20-internal-names.conf (role resolver_routing)
[Resolve]
DNS=192.168.0.20 192.168.0.70 192.168.0.71
Domains=~doku-lab.net ~home.arpa ~0.168.192.in-addr.arpa
```

## Known limitations

- No setting makes a scope prefer its first server again; ordered preference within one list does not exist.
- Containers on Proxmox (LXC) usually read `/etc/resolv.conf` with glibc instead, which tries the servers in order
  on every lookup and keeps no current server [inferred: Debian LXC templates do not install `systemd-resolved`;
  check per container with `systemctl is-active systemd-resolved`].

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-05 | Read man pages and `src/resolve/*.c` at tag v257.13; Debian trixie package page | statements above marked [verified] |
| 2026-12-05 | Behaviour on a guest | not verified (live checklist in the guide) |
