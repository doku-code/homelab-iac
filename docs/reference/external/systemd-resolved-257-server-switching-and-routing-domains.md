---
title: systemd-resolved 257 - server switching and routing domains
description: 'How systemd-resolved 257 (Debian 13) picks and switches DNS servers and routes a name to scopes: from the v257.13 man pages and source.'
published: true
tags:
- cli-reference
- current
- reference
- external
- cli
- dns
editor: markdown
date: '2026-12-09T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# systemd-resolved 257 - server switching and routing domains

> **ID:** REF-systemd-resolved-257-server-switching-and-routing-domains · **Type:** cli-reference · **Status:** current · **Updated:** 2026-12-09 · **Source:** Homelab/homelab-iac · commit [8d051ee3e526](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/8d051ee3e5263dcc6cb98cd610ca45dda8f320c6/docs/reference/external/systemd-resolved-257-server-switching-and-routing-domains.md) · `docs/reference/external/systemd-resolved-257-server-switching-and-routing-domains.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/systemd-resolved-257-server-switching-and-routing-domains.md)
>
> **Related:** [ADR-026: the VMs outside k3s list the internal DNS pair alone](/docs/decisions/adr-026-guests-route-internal-names-to-the-internal-dns-servers-only) · [Name resolution on guests](/docs/guides/name-resolution-on-guests) · [TASK-091 — Guests keep resolving internal names: no public resolver beside the internal pair, and an alert when a guest cannot resolve one](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-091-guests-keep-resolving-internal-names-no-public-resolver-besi.md) · [M015 — Recovery-critical services outside k3s](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/milestones/M015-recovery-critical-services-outside-k3s.md)

## Purpose

What decides which DNS server a guest's lookup goes to, read for [TASK-091](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-091-guests-keep-resolving-internal-names-no-public-resolver-besi.md)
and [ADR-026](/docs/decisions/adr-026-guests-route-internal-names-to-the-internal-dns-servers-only). Version: Debian 13 ships
`systemd-resolved 257.13-1~deb13u1` (packages.debian.org, trixie, 2026-12-05) \[verified: Debian package page\]. The
statements below come from tag `v257.13` of github.com/systemd/systemd; Debian's patches were not read \[unverified:
that none of them touches these files\].

## Server selection and switching

- Each scope (one per link with DNS servers, plus the global scope from `resolved.conf`) has a **current server**.
  A lookup goes to the current server only; the list is not asked in order per lookup \[verified:
  `dns_transaction_pick_server` uses `dns_scope_get_dns_server`, `resolved-dns-transaction.c`\].
- The current server moves to the **next entry of the list** when a transaction times out (packet lost), gets
  `REFUSED`, loses its TCP connection or cannot send; after the last entry it wraps to the first \[verified:
  `dns_transaction_retry(t, true)` → `dns_scope_next_dns_server` → `link_next_dns_server` / `manager_next_dns_server`;
  `on_transaction_timeout`, the `DNS_RCODE_REFUSED` branch, `on_transaction_stream_error`\].
- `SERVFAIL` is retried on the **same** server with a lower feature level, not a different one \[verified: the
  `DNS_RCODE_SERVFAIL` branch calls `dns_transaction_retry(t, false)`\].
- **Nothing moves the current server back to the first entry** while the current one answers: no timer, no health
  check of the earlier entries. It changes again only on a failure of the current server, a change of the list (the
  current server is unlinked) or a restart of the service \[verified: the only callers of `link_set_dns_server` /
  `manager_set_dns_server` with a non-failure reason are list changes and the lazy first pick\].
- A switch flushes the scope's cache (unless `StaleRetentionSec=` is set) \[verified: `link_set_dns_server`,
  `manager_set_dns_server`\].
- The UDP resend timeout is the constant `TRANSACTION_UDP_TIMEOUT_USEC` \[verified: `transaction_get_resend_timeout`\];
  its value was not read \[unverified\]. One lost reply is enough to switch.
- `FallbackDNS=` is used **only when no other DNS server is known** (no `DNS=`, no link servers): it is not a
  "use when the others fail" list \[verified: resolved.conf(5) `FallbackDNS=`; `manager_get_dns_server`\].

Consequence: a list "internal, internal, public" can settle on the public entry after one lost packet at each
internal entry (or one at the second after an earlier switch) and stay there while it answers.

## Routing a name to scopes

- For each name, every scope gets a match score: a matching routing domain (search domain or `~`route-only domain)
  scores by its number of labels; a scope that matches nothing is a candidate only as a **default route**, at a
  lower score (`DNS_SCOPE_MAYBE`); a reverse lookup inside a link's own subnet scores as a zero-label match on that
  link \[verified: `dns_scope_good_domain`, `resolved-dns-scope.c`\].
- The query goes **only to the scopes with the best score** \[verified: `dns_query_go`, `resolved-dns-query.c`;
  systemd-resolved.service(8) "Protocols and Routing"\]. Several scopes with the same best score are all asked; the
  first successful reply wins \[verified: same man page section\].
- The global scope's routing domains are `Domains=` of `resolved.conf` \[verified: `dns_scope_get_search_domains`
  returns `manager->search_domains` for the global scope\]. A global `~doku-lab.net` therefore scores 2 for
  `git.doku-lab.net`, against `DNS_SCOPE_MAYBE` for a link that is only a default route: the link's servers are not
  asked. A global `~.` scores 0, still above a default route: every name goes to the global servers only.
- A link that carries the same domain itself (a search domain from DHCP or cloud-init) ties with the global scope:
  both are asked and the first success wins \[verified: as above\]. The VMs from the repository's roots do carry
  `doku-lab.net` on their link \[observed: project, `infra-observability-01`, 2026-12-05\], so a global route-only
  domain cannot keep internal names off the link's servers there.
- The global scope is also a default route for names no routing domain matches, beside the links that are
  \[verified: `dns_scope_good_domain` returns `DNS_SCOPE_MAYBE` for both\].
- `/run/systemd/resolve/resolv.conf` (the "uplink" file) lists the global servers before the links' ones; glibc and
  Docker read its first three \[verified: `manager_compile_dns_servers`, `resolved-manager.c`: system-wide servers, then per link; observed: fact D of TASK-091\].
- `/etc/hosts` is answered before any routing \[verified: `dns_query_try_etc_hosts` first in `dns_query_go`\].

## systemd-networkd: the link's list

- A `.network` file's drop-in directory `<name>.network.d/` may live in `/etc/systemd/network` even when the file is in
  `/run/systemd/network` (netplan's units); drop-ins in `/etc` take precedence \[verified: systemd.network(5)\].
- `DNS=` with an empty value clears the servers assigned before it, the main file's included \[verified:
  systemd.network(5), `DNS=`\].
- `networkctl reload` re-reads the files; a file whose stats changed, drop-ins included, becomes a new network, and
  only the links using a changed one are reconfigured \[verified: networkctl(1) `reload`; `network_reload` compares
  `stats_by_path`, which `config_parse_many` fills for the drop-ins too\].
- That reconfiguration (flags 0, not clean) drops only dynamic configuration (DHCP, NDisc, IPv4LL, DHCP-PD) and
  configures the link again from the new network: static addresses and routes of the same file are requested again,
  not removed first \[verified: `link_reconfigure_impl`, `link_drop_dynamic_config`, `networkd-link.c`\]. The live
  checklist checks it with a ping running \[unverified live\].
- `networkctl status <if>` prints `Network File: <path>` \[verified: `networkctl-status-link.c`\].

## Docker 26.1.5 embedded resolver (containers on these VMs)

- Upstreams: the container's `dns:` list if given, else the nameservers of the host file Docker reads (the uplink
  file when the host uses the stub), at most three \[verified: `sandbox_dns_unix.go` `loadResolvConf`,
  `libnetwork/resolver.go` `maxExtDNS = 3`\].
- Per query, in order: an upstream that times out (4 s, `extIOTimeout`), fails to connect, or answers `SERVFAIL` or
  `REFUSED` is skipped for the next; no current server is kept \[verified: `forwardExtDNS`\].
- `dns_opt` values replace the options written into the container's `resolv.conf`, kept under the embedded resolver
  with only `ndots:0` added if missing \[verified: `OverrideOptions`, `TransformForIntNS`\]. Alertmanager v0.35.0 is built
  with the `netgo` tag on a busybox base, so it uses the pure-Go resolver \[verified: its `.promu.yml`, `Dockerfile`\]; the
  Go resolver reads `timeout:n` (default 5 s, 2 attempts) \[verified: Go 1.24 `net/dnsconfig_unix.go`\].

## Commands

| Command | Purpose | Notes |
|---------|---------|-------|
| `resolvectl status` | global and per-link lists, **Current DNS Server**, domains, default route | read-only |
| `resolvectl domain` | routing domains: `Global: …` then `Link N (ifname): …` | read-only |
| `resolvectl dns <if>` | `Link N (if): <servers>` | read-only; checked by `internal_resolvers` |
| `resolvectl log-level debug` | logs every switch and its reason | runtime only; `info` to undo |
| `resolvectl query --cache=no git.doku-lab.net` | one lookup through the routing, without the cache | read-only |
| `systemctl restart systemd-resolved` | re-read `resolved.conf.d/`, start again from each list's first server | lookups pause briefly |
| `networkctl` `DNS=` in a `.network` file | per-link list; an empty assignment clears earlier ones | systemd.network(5) \[verified\] |

## Usage example

`/etc/systemd/network/10-netplan-eth0.network.d/50-internal-resolvers.conf`, written by the role `doku.infra.internal_resolvers`:

```
[Network]
DNS=
DNS=192.168.0.70
DNS=192.168.0.71
```
then `networkctl reload`. The reload returns once the files are read; the link is reconfigured and resolved gets the
list afterwards, so a check right after it waits for `networkctl status <if>` to show `State: routable (configured)`
\[inferred from `network_reload` queuing the reconfiguration; the role retries each check\].

## Known limitations

- No setting makes a scope prefer its first server again; ordered preference within one list does not exist.
- Containers on Proxmox (LXC) usually read `/etc/resolv.conf` with glibc instead, which tries the servers in order
  on every lookup and keeps no current server \[inferred: Debian LXC templates do not install `systemd-resolved`;
  check per container with `systemctl is-active systemd-resolved`\].

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-05 | Read man pages and `src/resolve/*.c` at tag v257.13; Debian trixie package page | statements above marked \[verified\] |
| 2026-12-05 | Read networkd and networkctl at v257.13, Docker's libnetwork at v26.1.5, Go 1.24 `net` | sections above |
| 2026-12-05 | Facts on `infra-observability-01` read by the lead (link search domain, uplink file) | observed |
| 2026-12-05 | The drop-in and reload on a guest | not verified (live checklist in the guide) |
