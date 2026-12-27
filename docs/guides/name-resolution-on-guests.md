---
title: Name resolution on guests
description: Which resolver list each guest gets, why systemd-resolved stuck on a public resolver, the internal pair as the VMs' only resolvers, the alert, the runbook and the live checklist.
published: true
tags:
- guide
- current
- dns
- observability
- reliability
editor: markdown
date: '2026-12-09T00:00:00.000Z'
dateCreated: '2026-12-05T00:00:00.000Z'
---

# Name resolution on guests

> **ID:** GUIDE-name-resolution-on-guests · **Type:** guide · **Status:** current · **Updated:** 2026-12-09 · **Source:** Homelab/homelab-iac · commit [85f5fe7e85ff](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/85f5fe7e85ffeb6e44b6d6d665c08895dd896cff/docs/guides/name-resolution-on-guests.md) · `docs/guides/name-resolution-on-guests.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/name-resolution-on-guests.md)
>
> **Related:** [ADR-026: the VMs outside k3s list the internal DNS pair alone](/docs/decisions/adr-026-guests-route-internal-names-to-the-internal-dns-servers-only) · [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [systemd-resolved 257 - server switching and routing domains](/docs/reference/external/systemd-resolved-257-server-switching-and-routing-domains) · [TASK-091 — Guests keep resolving internal names: no public resolver beside the internal pair, and an alert when a guest cannot resolve one](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-091-guests-keep-resolving-internal-names-no-public-resolver-besi.md)

The LAN's DNS is the pair `dns-01` (`192.168.0.70`) and `dns-02` (`192.168.0.71`) behind the shared address
`192.168.0.20` (keepalived, AdGuard Home; [handoff](/docs/handoff)). This page says how the other guests reach it, what
went wrong on 2026-12-05, what [ADR-026](/docs/decisions/adr-026-guests-route-internal-names-to-the-internal-dns-servers-only)
(proposed, option (a)) changes, how to tell "this guest cannot resolve" from "the services are down", and how to roll
it out. Resolver behaviour: [systemd-resolved 257 reference](/docs/reference/external/systemd-resolved-257-server-switching-and-routing-domains).
"Fact A" to "fact F" are what the lead read on the guests on 2026-12-05 (TASK-091).

## Findings

### Which guest gets which list, and from where

The list comes from the OpenTofu root's `dns_servers` through the bpg `initialization { dns { servers } }` block.
On a VM Proxmox puts it on the cloud-init drive; cloud-init writes `/etc/netplan/50-cloud-init.yaml`, and netplan
generates `/run/systemd/network/10-netplan-eth0.network` with one `DNS=` per server and `Domains=doku-lab.net` (fact C,
on `infra-observability-01`). systemd-networkd hands the list and the search domain to systemd-resolved for the link;
programs ask the stub `127.0.0.53`, and Docker gives containers `/run/systemd/resolve/resolv.conf` (fact D). On a
container Proxmox writes `/etc/resolv.conf` at each start, read by glibc. No guest gets DNS from DHCP. The baseline
role (`doku.infra.headless_baseline`) sets nothing about resolvers.

| Root (guests) | Kind | Default list | Resolver on the guest | Exposed to the stuck-server trap |
| --- | --- | --- | --- | --- |
| observability (`infra-observability-01`) | VM | `.70 .71 9.9.9.9` | systemd-resolved, link `eth0`, search `doku-lab.net` (fact C) | **yes** (twice on 2026-12-05) |
| phase (`mgmt-secrets-01`) | VM | `.70 .71 9.9.9.9` | same image and root pattern \[inferred; step 1 reads it\] | **yes** |
| authentik (`infra-identity-01`) | VM | `.70 .71 9.9.9.9` | same \[inferred\] | **yes** |
| disposable-vm (`lab-disp-0x`) | VM | `.70 .71 9.9.9.9` (inline) | same \[inferred\] | **yes** |
| edge (`infra-edge-01/02`) | LXC | `.70 .71 9.9.9.9` | glibc reads `/etc/resolv.conf` | no: glibc asks in order on every lookup |
| vaultwarden (`mgmt-vault-01`) | LXC | `.70 .71 9.9.9.9` | glibc | no |
| media (`media-*`) | LXC | `.20 9.9.9.9` | glibc | no |
| home-assistant | VM, Home Assistant OS | `.20 9.9.9.9` | its own (no Ansible) | not known \[unverified\] |
| dns (`dns-01/02`) | VM | `9.9.9.9 1.1.1.1` | systemd-resolved without stub | no internal server by design: a DNS guest must not depend on itself |
| k3s, postgresql, storage, deploy-runner, ci-runner(-pool), legacy roots | VM/LXC | `.20` only | one server | no: one entry; the shared address moves in about 5 s |
| Proxmox hosts (not a root) | host | `.20` (fact F; `search doku-lab.net`, pve-compute `home.arpa`) | glibc, systemd-resolved inactive | no |

### How systemd-resolved chooses, and when it switches

Debian 13 ships systemd 257.13. Per link it asks **one current server**; one timeout, a `REFUSED` or a broken TCP
connection moves it to the next entry, and **nothing moves it back** while that entry answers; `FallbackDNS=` is used
only when no server is configured at all. With `.70 .71 9.9.9.9` a VM can land on `9.9.9.9` and stay: internal names
then do not resolve (`wiki`) or get their public address (`git`). It happened at about 12:10 and again at about 15:21,
an hour after a restart (fact A).

### Why the first design (a global route-only domain) does not work

It wrote `DNS=` the pair and `Domains=~doku-lab.net …` globally and left the link alone. On the real guests the link
carries the search domain `doku-lab.net` (fact C). A search domain is a routing domain too: link and global scope then
match `git.doku-lab.net` with the same two labels, resolved asks both and takes the first success, the public one
included. The global scope is also always a default route, so public names went to both scopes as well (review
finding 2). And resolved writes the global servers first into `/run/systemd/resolve/resolv.conf`, of which glibc and
Docker read three: containers would have lost the public entry for every name (review finding 1). Details: ADR-026.

### Why resolved left a server that was answering

Not established. AdGuard's log shows this client's queries answered in time (fact B), but it records what reached it
and what it sent, not what came back to the VM. What makes resolved 257 move to the next server, from its source
([reference](/docs/reference/external/systemd-resolved-257-server-switching-and-routing-domains)):

| Cause | Moves to the next server? | Seen on the DNS side? | Seen on the VM |
| --- | --- | --- | --- |
| A reply (or the query) lost on the way: congestion, a dropped IP fragment of a large UDP answer, the VM's UDP receive buffer full | yes, after one resend timeout | no (the query was answered) | `nstat` UDP and reassembly counters; debug log `Timeout reached on transaction` |
| A truncated answer, then the TCP retry fails or the connection breaks | yes | partly (the TCP attempt) | debug log; `resolvectl statistics` |
| `REFUSED` (an access rule, a rate limit, `refuse_any` for an ANY query from a program through the stub) | yes | yes, as REFUSED in the query log | debug log `Server returned REFUSED` |
| `SERVFAIL` | no: retried on the same server at a lower feature level | yes | notice `Using degraded feature set` |
| Feature-level probing: after a downgrade resolved retries the full feature set after 5 minutes, doubling to 6 hours; a failure during that probe can time out | through the timeout above | no | info `Grace period over, resuming full feature set`, notice `Using degraded feature set` |
| `NXDOMAIN` for a name completed with the search domain | no | yes | nothing |

The recurrence about an hour after a restart matches a doubling grace period (5, 10, 20, 40 minutes) as well as random
loss: it is a hypothesis for the commands below, not a finding. Read-only, now, on `infra-observability-01`:

```
journalctl -u systemd-resolved -o short-iso --since "2026-12-05 11:30" --until "2026-12-05 16:05" \
  | grep -Ei 'degraded|grace period|dnssec|truncat|fragment|switching'
resolvectl statistics
nstat -az UdpRcvbufErrors UdpInErrors IpReasmFails IpReasmTimeout IpReasmReqds; sleep 600; nstat -az UdpRcvbufErrors UdpInErrors IpReasmFails IpReasmTimeout IpReasmReqds
ip -s link show eth0
```

To see the next switch itself (the lead approves it for this one guest; runtime only, undone by `resolvectl log-level
info` or a restart of systemd-resolved, more journal volume while it runs):

```
sudo resolvectl log-level debug
journalctl -u systemd-resolved -f -o short-iso | grep -E 'Switching to|Timeout reached|REFUSED|truncated|feature level|Retrying transaction|fragment'
```

A capture, to compare query IDs with AdGuard's log, IP fragments included:

```
sudo timeout 3h tcpdump -ni eth0 -w /var/tmp/dns-091.pcap 'port 53 or (ip[6:2] & 0x1fff != 0)'
```

With the internal pair alone the guest still switches, between `.70` and `.71`; `resolvectl status eth0 | grep Current`
shows it, and the debug log says why. Also check on which node the VM runs: `pve-management` loses full-size frames in
bursts ([known issue](/docs/issues/bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte)), which a fragmented
answer would be.

## What changes (ADR-026, option (a))

### The VMs' link lists the internal pair alone

The role `doku.infra.internal_resolvers` (inputs: `ansible/vars/internal-resolvers.yml`), in this order, nothing changed before the last check passes:

1. Refuses a DNS guest (group `dns`, or `ansible_host` among the servers) and a public address in its list.
2. Skips a guest where `systemd-networkd` is not active (containers): reported, nothing written.
3. Finds the default route's interface (`ip -o -4 route show default`; exactly one) and the unit that configures it
   (`networkctl status <interface>`, line `Network File:`), refuses the link if that unit or the status shows DHCPv4
   (a lease would add its servers after the empty `DNS=`, and the reload restarts the DHCP client; no root uses DHCP
   today), and reads the interface's addresses.
4. Writes `/etc/systemd/network/<unit>.d/50-internal-resolvers.conf`:
   ```
   [Network]
   DNS=
   DNS=192.168.0.70
   DNS=192.168.0.71
   ```
   The empty `DNS=` clears the servers of the unit it extends (systemd.network(5)); drop-ins in `/etc` apply to a unit
   in `/run` and override it. The search domain stays.
5. Runs `networkctl reload` once (handler). The reload returns once the files are read; the link is reconfigured and
   resolved gets the list afterwards, so the role then waits for `networkctl status <interface>` to show
   `State: routable (configured)` and checks, each retried up to 10 times a second apart: `resolvectl dns <interface>`
   lists exactly the pair; the interface has the same IPv4 addresses as before; the default route is still on it;
   `resolvectl dns` (global and every link) lists no other server. What does not hold is reported with the commands to
   look at it and the rollback.

**What the reload does** (systemd v257.13 source and networkctl(1)): it re-reads the `.network` files and their drop-ins
(the drop-ins are part of each file's recorded stats, `network_reload`), and reconfigures only the links whose file
changed. The reconfiguration is not a clean one: it drops dynamic configuration only (DHCP, IPv6 RA, link-local), not
static addresses and routes, and requests the unit's static address and routes again (`link_reconfigure_impl` with
flags 0, `link_drop_dynamic_config`). networkd then gives resolved the new list; the current server was `9.9.9.9` or a
removed entry, so resolved starts from `.70`. No restart of systemd-resolved, no link down. Step 3 of the checklist
proves it with a ping running.

**Why a networkd drop-in, not netplan:** an override file under `/etc/netplan` needs `netplan apply`, which regenerates
every unit and reloads networkd for all of them, and whether a later file replaces or appends to the
`nameservers.addresses` list of an earlier one was not established \[unverified\]; the networkd drop-in's reset rule is
documented. **Cloud-init:** it writes `50-cloud-init.yaml` when it applies network configuration, by default only on
the first boot of a new instance (Proxmox changes the instance id when the VM's cloud-init settings change) \[cloud-init
documentation, not checked on this image\]; a rewrite does not touch the drop-in. The drop-in names the unit, so only a
renamed interface entry would orphan it; the role, rerun, finds the new unit.

**The pair, not `192.168.0.20`:** the shared address is held by one of the two, so it fails with that one and adds a
timeout before the other is asked; and glibc and Docker read three entries of the uplink file.

The roots are not changed. In bpg 0.112.0 a change of `initialization.dns.servers` is an in-place update (no
`ForceNew` in `proxmoxtf/resource/vm/vm.go` and `container/container.go`), but on a VM it rebuilds the cloud-init drive
and may count as a new instance at the next boot \[inferred\]: a separate decision.

### What containers get, and alert delivery

Docker gives each container its embedded resolver (`127.0.0.11`) with the upstreams it read from
`/run/systemd/resolve/resolv.conf` when the container was created: after the change `.70 .71` only. A container
created earlier keeps `.70 .71 9.9.9.9` until it is recreated (harmless: the embedded resolver asks in order on every
query). With both DNS guests down no container resolves anything, with one exception that matters:

- **Alertmanager** (`infra-observability-01`) gets `dns: [192.168.0.70, 192.168.0.71, 9.9.9.9]` and
  `dns_opt: ["timeout:10"]` in its Compose service (`observability_alertmanager_dns`). Docker 26.1.5's embedded
  resolver tries at most three upstreams in order on every query, 4 s each, and keeps no current server
  (`libnetwork/resolver.go`, `forwardExtDNS`) \[verified: source\]; with both members down the third answers after about
  8 s, so the container's Go resolver gets `timeout:10` instead of its default 5 s (Go `net/dnsconfig_unix.go`)
  \[verified: Go 1.24 source\]. Alertmanager v0.35.0 is built with the `netgo` tag (`.promu.yml`), which forces the
  pure-Go resolver, on a busybox base \[verified: its repository at v0.35.0\]; Docker keeps `dns_opt` in the container's
  `resolv.conf` under its embedded resolver, adding only `ndots:0` if missing (`OverrideOptions`, `TransformForIntNS`,
  v26.1.5) \[verified: source\]. With both members down a lookup takes about 8 to 9 s, inside the 10 s.
- Nothing else on these VMs needs a public name during a DNS outage: the databases are addressed by IP, Grafana's
  sign-in is internal, no mail is configured. Package updates, image pulls and ACME wait for the DNS pair.

### What a guest loses when the internal pair is unreachable

| Need | Before (public entry in the list) | After, on the VMs with the role |
| --- | --- | --- |
| Internal names | fail, or the public address | fail |
| Public names (packages, image pulls) | work through `9.9.9.9` | **fail** until a DNS guest is back |
| Alert delivery to Discord | worked through the containers' third entry | works: Alertmanager's own list |
| Agents' writes (`metrics`/`logs`) | pinned in `/etc/hosts` | same |
| Web probes by name on `infra-observability-01` | fail or go public | fail (and `InternalNamesNotResolving`) |
| Network probes (DNS servers, edge, Internet) | by address | same |
| Containers (edge pair, Vaultwarden, media) | unchanged: glibc, public entry last | unchanged |

## Telling "this guest cannot resolve" from "the services are down"

Every host with the Alloy agent asks its own first resolver for `git.doku-lab.net` every minute and expects a
`192.168.0.x` address. Series, with `instance` = the host:

- `probe_success{job="integrations/blackbox/internal-name"}`: 1 when a LAN address came back;
- `probe_dns_query_succeeded{…}`: 0 when the resolver did not answer at all;
- `probe_dns_answer_rrs{…}`: 0 when it answered without a record (no such name).

What the first resolver is per host group, and why the probe is right there:

| Hosts | First `nameserver` | Why `git.doku-lab.net` → `192.168.0.21` | Source |
| --- | --- | --- | --- |
| VMs with the role (observability, phase, authentik, disposable) | `127.0.0.53` | the stub asks `.70`/`.71` only | fact C for observability; the others read in step 1 |
| k3s servers, PostgreSQL members, storage, deploy runner | `127.0.0.53` with `.20` on the link \[inferred: Debian cloud image, root default `.20`\] | `.20` is the LAN DNS | lead reads `grep nameserver /etc/resolv.conf; resolvectl dns` on one of each before step 7 |
| Proxmox hosts | `192.168.0.20` | the LAN DNS | fact F |

A host whose first resolver does not know the name shows 0 from the first scrape: set `alloy_agent_resolver_probe:
false` for it or fix its list. `alloy fmt`, which the role runs before writing the configuration, checks the syntax
only, not the components' arguments or the embedded blackbox configuration: the checklist rolls the agent out to one
host first and checks the component.

`InternalNamesNotResolving` (warning, 5 minutes) names the host:

| Firing | Means | Do |
| --- | --- | --- |
| `AccessNotAsDeclared` for many names (and `ServiceNotAnswering` for `openproject` and `phase`) with `InternalNamesNotResolving` for `infra-observability-01` | the probing guest cannot resolve; the services are probably up | below, on `infra-observability-01` |
| `AccessNotAsDeclared` or `ServiceNotAnswering` alone | the services (or the edge) really do not answer | `EdgeDown`, the service's own page, the [accessibility dashboard](/docs/guides/tracing-a-failed-request#synthetic-access-checks-task-104) |
| `InternalNamesNotResolving` on many hosts and `LanDnsDown` | the DNS pair is down | the DNS guests |
| `InternalNamesNotResolving` on one host, DNS probes fine | that host's resolver | below |

On the guest:

```
resolvectl status eth0     # Current DNS Server: 192.168.0.70 or .71; DNS Servers: the two; DNS Domain: doku-lab.net
resolvectl query --cache=no git.doku-lab.net    # expect 192.168.0.21
ls /etc/systemd/network/*.network.d/            # 50-internal-resolvers.conf beside the netplan unit's name
```

A guest listing `9.9.9.9` again lost its drop-in (or its unit was renamed): run `make resolver-configure` for it.

## Live checklist (lead)

Nothing here touches the DNS guests, pfSense, DNS records or the shared address. From the workstation in
`~/repos/homelab-iac` after the branch is merged. `<if>` is the interface of the default route (`eth0` on
`infra-observability-01`).

1. **Read-only survey** of `infra-observability-01`, `mgmt-secrets-01`, `infra-identity-01`:
   ```
   ssh <guest> 'systemctl is-active systemd-networkd systemd-resolved; ip -o -4 route show default;
     networkctl status eth0 | grep -E "Network File|DNS"; resolvectl dns; resolvectl domain;
     ls -la /etc/systemd/network; cat /run/systemd/resolve/resolv.conf; head -3 /etc/resolv.conf'
   ```
   Expected: `active` twice; one `default via 192.168.0.1 dev eth0`; `Network File: /run/systemd/network/10-netplan-eth0.network`;
   link servers `.70 .71 9.9.9.9` (on `infra-observability-01` `.70 .71`: the lead's runtime measure of 16:02Z);
   domain `doku-lab.net`; `/etc/systemd/network` empty; `nameserver 127.0.0.53`. Anything else: stop and report.
2. **Check mode on the three named VMs:**
   `make resolver-configure RESOLVER_CONFIGURE_APPROVED=yes RESOLVER_ANSIBLE_ARGS=--check`.
   Expected per host: `changed=2` (the directory, and "Show the drop-in that would be written" listing the four lines),
   `failed=0`; no reload; the checks after the reload are skipped. Measured on a stand-in guest by `tests/resolver.py`.
   The order of the real runs below keeps the secret store (`mgmt-secrets-01`) for last: if a reload broke a guest's
   network, every later step that reads the store would stop.
3. **A disposable VM first.** The role runs in its playbook, right after the baseline, so one
   `make disposable-vm-up DISPOSABLE_VM_APPROVED=yes DISPOSABLE_OWNER=<who>` exercises it on a guest born with
   `.70 .71 9.9.9.9`. As soon as the result names the slot, start `ping -i 0.2 192.168.0.24N` from the workstation and
   leave it running through the configuration. Expected: exit code 0 and the orchestrator's usual checks, unchanged
   (`ssh_hostname`, `cloud-init status`, the services active, `node_load1` in VictoriaMetrics: the agent writes through
   names pinned in `/etc/hosts`); the role's own checks after the reload are part of the configuration step, so a
   failure there would end the run with exit code 1 and the usual teardown. The ping loses nothing. Then, on the VM
   (`ssh debian@192.168.0.24N`):
   `resolvectl dns` → `Global:` empty, `Link 2 (eth0): 192.168.0.70 192.168.0.71`, no other server;
   `cat /run/systemd/resolve/resolv.conf` → those two and `search doku-lab.net`;
   `resolvectl query --cache=no git.doku-lab.net` → `192.168.0.21`; `resolvectl query --cache=no deb.debian.org` → an
   answer; `journalctl -u systemd-networkd -b | grep -i reconfiguring` →
   `eth0: Reconfiguring with /run/systemd/network/10-netplan-eth0.network (dropins: …50-internal-resolvers.conf)` and
   no address removed. **The proof** on this VM, with a rule on the VM itself:
   ```
   sudo nft add table inet task091
   sudo nft 'add chain inet task091 out { type filter hook output priority 0; }'
   sudo nft add rule inet task091 out ip daddr 192.168.0.70 udp dport 53 drop
   sudo nft add rule inet task091 out ip daddr 192.168.0.70 tcp dport 53 drop
   for i in 1 2 3 4 5; do resolvectl query --cache=no git.doku-lab.net; done; resolvectl status eth0 | grep Current
   ```
   Expected: `192.168.0.21` every time (the first after a few seconds), current server `192.168.0.71`. Then the same
   two rules for `192.168.0.71`: `git.doku-lab.net` **fails** and so does `deb.debian.org` (the price of option (a)),
   never a public address. `sudo nft delete table inet task091`; `git.doku-lab.net` → `192.168.0.21` again. Then
   `make disposable-vm-down DISPOSABLE_VM_APPROVED=yes DISPOSABLE_NAME=lab-disp-0N`: exit code 0.
4. **`infra-identity-01`**, ping running (`ping -i 0.2 192.168.0.54`):
   `make resolver-configure RESOLVER_CONFIGURE_APPROVED=yes RESOLVER_LIMIT=infra-identity-01`. Expected: `changed=3`
   (directory, drop-in, reload), `failed=0`, the ping loses nothing; on the VM the same reads as in step 3 (without
   the proof). Containers: `docker exec <one of Authentik's containers> cat /etc/resolv.conf` shows the upstreams it was
   created with (Docker writes them as a comment, format not checked): still `.70 .71 9.9.9.9` until the next
   `docker compose up` recreates it, harmless (the embedded resolver asks in order). A second run: `changed=0`.
   Sign in once through `https://auth.doku-lab.net/`.
5. **`infra-observability-01`**, ping running (`ping -i 0.2 192.168.0.55`):
   `make resolver-configure RESOLVER_CONFIGURE_APPROVED=yes RESOLVER_LIMIT=infra-observability-01`. Expected as in step 4.
   This replaces the lead's runtime measure (fact E): the drop-in is persistent and the reload hands networkd's list to
   resolved, the same two servers; nothing else to undo, and a reboot or `sudo networkctl reconfigure eth0` keeps
   `.70 .71`. Then `make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes` with the store paths the handoff
   names for it (check mode first: `OBSERVABILITY_ANSIBLE_ARGS=--check`, which shows the `dns`/`dns_opt` lines of the
   Compose file) recreates Alertmanager with its own list; the role runs there too and reports `changed=0`. Expected:
   `docker exec <alertmanager container> cat /etc/resolv.conf` → `nameserver 127.0.0.11` and `options timeout:10`
   (Docker keeps the overriding options and adds only `ndots:0` if missing); `docker exec <alertmanager container>
   nslookup discord.com` → an answer (the image is busybox-based). Optional, approved separately: step 3's two rules on
   this VM, and an alert still reaches Discord (about 8 to 9 s per lookup, inside the 10 s timeout).
6. **`mgmt-secrets-01` last**, ping running (`ping -i 0.2 192.168.0.38`):
   `make resolver-configure RESOLVER_CONFIGURE_APPROVED=yes RESOLVER_LIMIT=mgmt-secrets-01`. Expected as in step 4; then
   one read from the store (`scripts/secrets.py` for any path the next step needs) works.
7. **The probe, one host first** (review finding 6): `scripts/secrets.py run /switch /garage /access-point -- make observability-agents
   OBSERVABILITY_AGENTS_APPROVED=yes OBS_ANSIBLE_ARGS=--limit=infra-identity-01`. On the host: `systemctl status alloy`
   (active, no restart loop); `journalctl -u alloy --since -5min | grep -i resolver` (no error); the component's health
   in Alloy's interface (`curl -s http://127.0.0.1:12345/api/v0/web/components`, entry `prometheus.exporter.blackbox.resolver`,
   healthy) \[field names not checked\]. In VictoriaMetrics: `probe_success{job="integrations/blackbox/internal-name",instance="infra-identity-01"}`
   exists and is 1. Then the other agent hosts, then `make observability-hosts OBSERVABILITY_HOSTS_APPROVED=yes`
   (Proxmox hosts), then the rule with `observability-configure`. Before the k3s and PostgreSQL hosts get it, read their
   first resolver (table above).

**Rollback:** on a guest, `sudo rm /etc/systemd/network/10-netplan-eth0.network.d/50-internal-resolvers.conf && sudo
networkctl reload`: the link is back to cloud-init's `.70 .71 9.9.9.9` (and to the trap). In the repository, remove the
role's line from the four playbooks. Alertmanager: drop `dns`/`dns_opt` and run `observability-configure`. The probe:
`alloy_agent_resolver_probe: false` and `make observability-agents`.
