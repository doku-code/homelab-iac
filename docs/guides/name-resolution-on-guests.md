---
id: GUIDE-name-resolution-on-guests
title: Name resolution on guests
summary: Which resolver list each guest gets, why systemd-resolved stuck on a public resolver (2026-12-05), the internal-name routing, the alert, the runbook and the live checklist.
type: guide
status: current
importance: 4
created: 2026-12-05
updated: 2026-12-05
tags: [guide, dns, observability, reliability]
topics: [dns, systemd-resolved, resolver, probes]
related: [ADR-026, ADR-020, REF-systemd-resolved-257-server-switching-and-routing-domains, TASK-091]
source_paths: [ansible/roles/resolver_routing, ansible/playbooks/configure-resolver.yml, ansible/roles/alloy_agent, services/observability/alerts.yml]
---

# Name resolution on guests

The LAN's DNS is the pair `dns-01` (`192.168.0.70`) and `dns-02` (`192.168.0.71`) behind the shared address
`192.168.0.20` (keepalived, AdGuard Home; [handoff](../handoff.md)). This page says how the other guests reach it, what
went wrong on 2026-12-05, what [ADR-026](../decisions/ADR-026-guests-route-internal-names-to-the-internal-dns-servers-only.md)
(proposed) changes, how to tell "this guest cannot resolve" from "the services are down", and how to roll it out.
Resolver behaviour cited here: [systemd-resolved 257 reference](../reference/external/systemd-resolved-257-server-switching-and-routing-domains.md).

## Findings (TASK-091, 2026-12-05)

### Which guest gets which list, and from where

The list comes from the OpenTofu root's `dns_servers` (variable default, or inline for the disposable VMs) through the
`initialization { dns { servers } }` block of the bpg provider: Proxmox writes it into the cloud-init drive of a VM,
or into `/etc/resolv.conf` of a container at each start. No guest gets DNS from DHCP (every root sets a static
address). Neither the baseline role (`doku.infra.headless_baseline`, an external pinned collection) nor any role in
this repository changed resolver settings before TASK-091, except `adguard_home` on the DNS guests (stub listener off).

| Root (guests) | Kind | Default list | Resolver on the guest | Exposed to the stuck-server trap |
| --- | --- | --- | --- | --- |
| observability (`infra-observability-01`) | VM | `.70 .71 9.9.9.9` | systemd-resolved (cloud-init network config, per link) | **yes** (2026-12-05) |
| phase (`mgmt-secrets-01`) | VM | `.70 .71 9.9.9.9` | systemd-resolved | **yes** |
| authentik (`infra-identity-01`) | VM | `.70 .71 9.9.9.9` | systemd-resolved | **yes** |
| disposable-vm (`lab-disp-0x`) | VM | `.70 .71 9.9.9.9` (inline) | systemd-resolved | **yes** |
| edge (`infra-edge-01/02`) | LXC | `.70 .71 9.9.9.9` | glibc reads `/etc/resolv.conf` | no: glibc asks in order on every lookup |
| vaultwarden (`mgmt-vault-01`) | LXC | `.70 .71 9.9.9.9` | glibc | no |
| media (`media-*`) | LXC | `.20 9.9.9.9` | glibc | no |
| home-assistant | VM, Home Assistant OS | `.20 9.9.9.9` | its own (not Debian, no Ansible) | not known [unverified] |
| dns (`dns-01/02`) | VM | `9.9.9.9 1.1.1.1` | systemd-resolved without stub | no internal server by design: a DNS guest must not depend on itself |
| k3s, postgresql, storage, deploy-runner, ci-runner, ci-runner-pool, legacy roots | VM/LXC | `.20` only | one server | no: a single entry, the shared address moves in about 5 s |

"systemd-resolved" for the VMs and "glibc" for the containers are what the roots and images imply (Debian 13 cloud
images run systemd-networkd and systemd-resolved; Proxmox writes the container's `resolv.conf`); only
`infra-observability-01` was seen. Check each with `systemctl is-active systemd-resolved` (live checklist, step 1).

### How systemd-resolved chooses, and when it switches

Debian 13 ships systemd-resolved 257.13. Per scope (each link, plus the global settings) it asks **one current
server**; one timeout, a `REFUSED` or a broken connection moves it to the next entry, and **nothing moves it back**
while that entry answers; `FallbackDNS=` is used only when no server is configured at all. With
`.70 .71 9.9.9.9`, two misses (or one after an earlier switch) leave a guest on `9.9.9.9` until a failure there, a list
change or a restart. Then an internal name that only AdGuard answers does not resolve (`wiki`) and one that also
exists publicly gets its public address (`git`): the eight `ServiceNotAnswering` alerts of 2026-12-05. Details and
sources: [reference](../reference/external/systemd-resolved-257-server-switching-and-routing-domains.md).
What made the internal servers miss queries on 2026-12-05 is not established.

### What a guest loses when the internal pair is unreachable

| Need | With a public entry in the list | Internal servers only |
| --- | --- | --- |
| Internal names (`*.doku-lab.net`, `*.home.arpa`) | fail, or the public address for names that have one | fail |
| Package updates (deb.debian.org, apt.grafana.com, Docker's repository) | work | fail |
| Image pulls from public registries | work | fail |
| Image pulls from `git.doku-lab.net` (runners, Compose guests) | public address: through the tunnel, if it admits it [unverified] | fail |
| ACME on the edge pair (Let's Encrypt, Cloudflare API for DNS-01) | work (`edge_acme_resolvers` ask 1.1.1.1/9.9.9.9 directly for propagation; the endpoints resolve through the list) | fail: no renewal (certificates last 90 days, so not urgent) |
| Edge pair's upstreams | not affected: every backend in `ansible/vars/edge.yml` is an address | not affected |
| Monitoring: agents' writes | not affected: `metrics`/`logs` names are pinned in `/etc/hosts` (`alloy_agent`) | not affected |
| Monitoring: web probes on `infra-observability-01` | names fail or go public: every probe by name reports its service down | names fail: same |
| Monitoring: network probes (DNS servers, edge, Internet, pfSense) | by address: not affected | not affected |

## What changes (ADR-026, option (b))

`ansible/roles/resolver_routing` writes `/etc/systemd/resolved.conf.d/20-internal-names.conf`:

```
[Resolve]
DNS=192.168.0.20 192.168.0.70 192.168.0.71
Domains=~doku-lab.net ~home.arpa ~0.168.192.in-addr.arpa
```

systemd-resolved sends a name only to the scopes whose routing domain matches it with the most labels: internal names
go to these three servers only, never to the link's list with `9.9.9.9`; every other name keeps the link's list,
public entry included. The role then reads `resolvectl domain` and fails if a link carries one of these domains
itself (that would tie and bring the link's list back in). It does nothing on a guest without systemd-resolved, and
refuses the DNS guests. It runs right after the baseline in `configure-observability.yml`, `configure-phase.yml`,
`configure-authentik.yml` and `configure-disposable-vm.yml` (a new guest is born with it), and alone in
`configure-resolver.yml` (`make resolver-configure`).

The roots keep their lists. In bpg 0.112.0 the `initialization.dns.servers` of a VM and of a container are updated in
place, not replaced (no `ForceNew` in `proxmoxtf/resource/vm/vm.go` and `container/container.go` at v0.112.0), but
on a VM the change rebuilds the cloud-init drive, and cloud-init may treat the new configuration as a new instance at
the next boot (host keys, users) [inferred, unverified]: the role owns the running guests instead. Option (a) is
`resolver_routing_domains: ["."]`.

## Telling "this guest cannot resolve" from "the services are down"

Every host with the Alloy agent asks its own first resolver (`127.0.0.53` on a VM with systemd-resolved) for
`git.doku-lab.net` every minute and expects a `192.168.0.x` address. Series, with `instance` = the host:

- `probe_success{job="integrations/blackbox/internal-name"}`: 1 when a LAN address came back;
- `probe_dns_query_succeeded{job="integrations/blackbox/internal-name"}`: 0 when the resolver did not answer at all;
- `probe_dns_answer_rrs{job="integrations/blackbox/internal-name"}`: 0 when it answered without a record (no such name).

`InternalNamesNotResolving` (warning, 5 minutes) names the host. Reading the alerts together:

| Firing | Means | Do |
| --- | --- | --- |
| `ServiceNotAnswering` for several services and `InternalNamesNotResolving` for `infra-observability-01` | the probing guest cannot resolve; the services are probably up | below, on `infra-observability-01` |
| `ServiceNotAnswering` alone | the services (or the edge) really do not answer | `EdgeDown`, the service's own page |
| `InternalNamesNotResolving` on many hosts and `LanDnsDown` | the DNS pair is down | the DNS guests |
| `InternalNamesNotResolving` on one host, DNS probes fine | that host's resolver | below |

On the guest:

```
resolvectl status          # "Current DNS Server" per scope: 9.9.9.9 on the link is normal, on Global it is not
resolvectl domain          # Global: ~doku-lab.net ~home.arpa ~0.168.192.in-addr.arpa; no Link line with them
resolvectl query --cache=no git.doku-lab.net    # expect 192.168.0.21
```

Quick repair, as on 2026-12-05: `sudo systemctl restart systemd-resolved` (starts again from each list's first
server). A guest without the drop-in, answering `git.doku-lab.net` with a public address, is the trap described above:
apply the role.

## Live checklist (lead)

Nothing here touches the DNS guests, pfSense, DNS records or the shared address. Every command runs from the
workstation in `~/homelab-iac` after the branch is merged.

1. **Read-only survey.** For each VM of the table (`infra-observability-01`, `mgmt-secrets-01`, `infra-identity-01`):
   `ssh <guest> 'systemctl is-active systemd-resolved; resolvectl status | sed -n "1,25p"; resolvectl domain'`.
   Expected: `active`; the three servers on `Link 2 (eth0)` (or the guest's interface), no `Global` servers;
   `Global:` and the link without domains. A link that shows `doku-lab.net` stops the rollout (the role would fail
   anyway): report it. Containers (`infra-edge-01/02`, `mgmt-vault-01`): expect `inactive` and
   `nameserver` lines in `/etc/resolv.conf`.
2. **Check mode on all three:**
   `make resolver-configure RESOLVER_CONFIGURE_APPROVED=yes RESOLVER_ANSIBLE_ARGS=--check`.
   Expected per host: the drop-in shown as a diff (`changed`), the handler not run, `failed=0`.
3. **One unimportant guest first:** `mgmt-secrets-01` (Phase is read at deploy time, not by running services):
   `make resolver-configure RESOLVER_CONFIGURE_APPROVED=yes RESOLVER_LIMIT=mgmt-secrets-01`. Expected: `changed=2`
   (drop-in, restart), `failed=0`. Then on the guest:
   `resolvectl domain` → `Global: ~doku-lab.net ~home.arpa ~0.168.192.in-addr.arpa`;
   `resolvectl query --cache=no git.doku-lab.net` → `192.168.0.21`; `resolvectl query --cache=no deb.debian.org` → an
   answer.
4. **Prove it on that guest.** Make `192.168.0.20` and `192.168.0.70` unreachable *for this guest only*, with a rule on
   the guest itself, removed afterwards:
   ```
   sudo nft add table inet task091
   sudo nft 'add chain inet task091 out { type filter hook output priority 0; }'
   sudo nft add rule inet task091 out ip daddr '{ 192.168.0.20, 192.168.0.70 }' udp dport 53 drop
   sudo nft add rule inet task091 out ip daddr '{ 192.168.0.20, 192.168.0.70 }' tcp dport 53 drop
   for i in 1 2 3 4 5; do resolvectl query --cache=no git.doku-lab.net; done
   resolvectl status | grep -A1 -i 'current dns'
   ```
   Expected: every query answers `192.168.0.21` (the first ones after a few seconds of timeouts), `Global` current
   server `192.168.0.71`. Then also drop `192.168.0.71` and query again: `git.doku-lab.net` **fails** (no public
   answer), `resolvectl query --cache=no deb.debian.org` still answers (the link's public entry). Remove the rules:
   `sudo nft delete table inet task091`; query `git.doku-lab.net` again → `192.168.0.21`. Record the outputs in TASK-091.
5. **The rest:** `make resolver-configure RESOLVER_CONFIGURE_APPROVED=yes` (observability and authentik; the restart
   pauses lookups for under a second). Disposable VMs get it at their next lease.
6. **The probe:** `scripts/secrets.py run /switch /garage -- make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes`
   (one host first with `OBS_ANSIBLE_ARGS=--limit=mgmt-secrets-01`), `make observability-hosts OBSERVABILITY_HOSTS_APPROVED=yes`,
   then `make observability-configure ...` for the new rule. Expected in VictoriaMetrics:
   `probe_success{job="integrations/blackbox/internal-name"}` = 1 for every agent host; during step 4's second part
   (repeated with the probe in place) it goes to 0 for that host and `InternalNamesNotResolving` fires after 5 minutes.
   A Proxmox host or k3s node whose first `nameserver` is not a resolver that knows `git.doku-lab.net` shows 0:
   set `alloy_agent_resolver_probe: false` for it or fix its list.

**Rollback:** on a guest, `sudo rm /etc/systemd/resolved.conf.d/20-internal-names.conf && sudo systemctl restart
systemd-resolved` (the link's list is untouched, so the guest is back to its old behaviour); in the repository, revert
the role's lines in the four playbooks. The probe: `alloy_agent_resolver_probe: false` and `make observability-agents`.
