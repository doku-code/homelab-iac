---
title: 'Alerts: what fires, what to read first'
description: What the alerts added after the 2026-12-07 outage mean and what to read first, the inhibitions, Kubernetes rules without kube-state-metrics, the safe delivery test, the platform's own metrics.
published: true
tags:
- guide
- current
- observability
- alerting
- kubernetes
- etcd
editor: markdown
date: '2026-12-23T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# Alerts: what fires, what to read first

> **ID:** GUIDE-alerts · **Type:** guide · **Status:** current · **Updated:** 2026-12-23 · **Source:** Homelab/homelab-iac · commit [80381af708bb](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/80381af708bb03e68d9f7c72e2b4331bf2518096/docs/guides/alerts.md) · `docs/guides/alerts.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/alerts.md)
>
> **Related:** [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) · [Firewall log pipeline](/docs/guides/firewall-log-pipeline) · [Name resolution on guests](/docs/guides/name-resolution-on-guests) · [Tracing a failed request](/docs/guides/tracing-a-failed-request) · [TASK-104 — Automated accessibility verification: synthetic checks of every user-facing URL (DNS, TLS, expected response or login redirect) with alerts and an overview](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-104-automated-accessibility-verification-synthetic-checks-of-eve.md)

The rules are `services/observability/alerts.yml`, evaluated every minute by vmalert on `infra-observability-01`
(outside k3s, [ADR-020](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k));
Alertmanager (`ansible/roles/observability/templates/alertmanager.yml.j2`) sends everything to one Discord channel,
one message per alert name and severity (`group_by`), a critical one again every hour, the CI regression warnings
once a day ([CI runners](/docs/guides/ci-runners)). `tests/observability.py`
checks each rule's shape, that every series a rule reads is collected, and the inhibitions. This page covers the
rules added after the outage of 2026-12-07; the others are described with their service
([PostgreSQL backups](/docs/guides/postgresql-backups), [wiki](/docs/guides/wiki),
[TrueNAS](/docs/guides/truenas-metrics-alerts-and-apps-as-files), [name resolution](/docs/guides/name-resolution-on-guests)).

## The outage of 2026-12-07 and what was missing

pve-core was down 11:13-13:38 UTC (k3s-server-02, pg-01, dns-01, infra-edge-02, ts-router-01). The redundancy
alerts fired as designed. Nothing fired for what nearly took the cluster down: k3s-server-03 (6 GiB, no swap) at
13-15 % available memory from 11:27, thrashing from about 13:17 (load 190, PSI some 56 %) with kernel OOM kills;
etcd losing its leader, k3s exiting on k3s-server-01 at 13:18:11 and on k3s-server-03 at 13:35:07; the API address
not answering for a while. `MemoryPressure` wanted under 8 % for 15 minutes; kube-state-metrics was rescheduled and
the rules built on it were silent while it was away; `ProxmoxHostSilent` and `HostSilent` stopped an hour into the
outage (their one-hour look-back window emptied).

What VictoriaMetrics holds of the etcd sequence (the lead's reading): every collected `etcd_server_has_leader` read 1,
and so did `up{job="apiserver"}`; k3s-server-03's scrapes failed from 13:19 to 13:34 (the node was stalled) and
k3s-server-01's k3s was down 13:18:11-13:35:39, so from 13:19 no member answered at all. `EtcdNoLeader` (a member
answering 0) would not have fired. `EtcdQuorumAtRisk` covers it: fewer than two members with a successful scrape
(`up == 1`) for 3 minutes, from 13:22, as long as the count of nothing reads 0 (next section). A failed scrape
writes `up 0`; a target that is gone leaves no series and counts out once its last sample is 5 minutes old (from
13:26 in that case; `KubernetesNodesLost`, from the agents alone, from 13:27); both are tested (`tests/observability.py`, `fixture_rules`).

**A count of nothing is silent.** `count(...)` and `sum(...)` over no series give no sample, not 0, so a rule such as
`count(up{job="etcd"} == 1) < 2` stopped exactly when no member was left. Every count of healthy members now reads
`(count(...) or vector(0))`: `PostgresNoPrimary`, `PostgresMemberMissing`, `PostgresSingleMember`,
`KubernetesControlPlaneDegraded`, `KubernetesNodesLost`, `EtcdMembersMissing`, `EtcdQuorumAtRisk` (and
`PBSWeeklyBackupSeriesMissing`, which already did). `KubernetesMetricsSourceMissing` has `absent()` companions. The
other sums are not counts of something healthy (latencies, drops, pods not ready, the N-1 demand, the rise of
TrueNAS alerts): empty is the healthy case or the source alerts say it. The test lists each of them.

## The new alerts

| Alert | Severity | Means | Read first |
|---|---|---|---|
| `MemoryAvailableLow` | warning | under 15 % of memory available, averaged over 10 minutes, for 10 more | `top -o %MEM` on the host; on a k3s node `kubectl top pods -A --sort-by=memory` |
| `MemoryAvailableCritical` | critical | under 10 % for 5 minutes: without swap the page cache is all that is left | the same, then move or stop the largest workload |
| `MemoryStalling` | warning | tasks waited for memory over 10 % of the time (PSI some, 5 minutes) | `cat /proc/pressure/memory`; the memory alerts above |
| `MemoryThrashing` | critical | over 30 % (56 % on 2026-12-07): load climbs, services time out | as above; expect `HostOomKill` |
| `CpuPressureHigh` | warning | tasks waited for a CPU over 60 % of the time (PSI cpu some, 5 minutes) for 30 minutes: longer than one merge-gate unit at its budget (TASK-120) | `top`; on the workstation `systemd-cgtop`: the merge gate's units and `dokulab-workers.slice` |
| `CpuSaturated` | critical | over 90 % for 15 minutes: a runnable task waits nearly all the time (the workstation on 2026-12-07: load above 20 on 12 CPUs); holds `CpuPressureHigh` | as above; stop or pause the largest consumer |
| `SwapFilling` | warning | three quarters of the swap used for 30 minutes (hosts without swap give no series) | `free -h`; the memory alerts say whether it thrashes |
| `SwapNearlyFull` | critical | 95 % for 10 minutes: the next allocation without a page is the OOM killer's (the workstation's 4 GiB were full on 2026-12-07); holds `SwapFilling` | as above; expect `HostOomKill` |
| `DiskFillingUp` | warning | a disk (not tmpfs) over 75 %, or over 60 % and full within 4 days at the last day's rate, for an hour (TASK-125: the workstation's 53 to 76 % of 2026-12-07 warns near 70 % when it takes three days, at 75 % when it takes six) | `df -h`, `du -xh -d1` from the mount; on the workstation `make lead-cleanup` (dry run), then `make lead-cleanup-apply LEAD_CLEANUP_APPROVED=yes` |
| `DiskAlmostFull` | warning | over 85 % for 15 minutes (unchanged); holds `DiskFillingUp` of the same disk | as above, now |
| `TmpfsFilling` | warning | a tmpfs `/tmp` (the workstation's, 7.6 GB of memory, the sessions' scratch) three quarters full for 10 minutes; holds `DiskAlmostFull` of the same mount | `du -xh -d1 /tmp`; `make lead-cleanup` as above (finished sessions' temporary directories) |
| `HostOomKill` | warning | the kernel killed a process for lack of memory (any host, agent counter `node_vmstat_oom_kill`): the global OOM killer or a cgroup's own limit (a container's) alike | `journalctl -k -g 'Out of memory'` on the host: what was killed; in k3s, `ContainerOomKilled` names the container |
| `KubernetesApiDown` | critical | `https://192.168.0.45:6443` (kube-vip) gives no answer for 2 minutes, probed from the observability VM | `KubernetesApiServerNotAnswering`, `EtcdNoLeader`; `journalctl -u k3s` on the servers |
| `KubernetesApiServerNotAnswering` | warning | one server's port 6443 gives no answer for 3 minutes | `systemctl status k3s` and `journalctl -u k3s` on it |
| `K3sServiceRestarted` | warning | systemd restarted `k3s.service` (its `NRestarts` rose) in 15 minutes | `journalctl -u k3s -b`: the lines before "Main process exited" (no leader, OOM) |
| `K3sServiceNotActive` | warning | `k3s.service` not active for 3 minutes (starting, failed, stopped) | `systemctl status k3s`; a start that hits its timeout shows here |
| `KubernetesNodeNotReady` | warning | a node not Ready (False or Unknown) for 3 minutes | `kubectl describe node`; the host's own alerts |
| `KubernetesControlPlaneDegraded` | warning | fewer than 3 k3s servers Ready for 5 minutes: no further loss survives | which server, and why (`KubernetesNodeNotReady`) |
| `KubernetesNodesLost` | critical | fewer than 2 k3s servers send metrics (their agents, 5 minutes) or are Ready, for 3 minutes: the second failure | `HostSilent` and `KubernetesNodeNotReady` name them; `EtcdQuorumAtRisk` |
| `PostgresSingleMember` | critical | one PostgreSQL member running (or none), for 3 minutes: the second failure | `make postgresql-status`; the hosts of the missing members |
| `EtcdNoLeader` | critical | an etcd member has had no leader for 1 minute: no write succeeds, k3s exits when it lasts | `journalctl -u k3s -g leader` on the servers; the memory and fsync alerts |
| `EtcdLeaderChangesFrequent` | warning | 4 or more leader changes in 15 minutes | fsync latency, memory pressure, the network between servers |
| `EtcdMembersMissing` | warning | fewer than 3 members report metrics for 5 minutes | the server that is missing |
| `EtcdQuorumAtRisk` | critical | fewer than 2 report for 3 minutes | as above, at once |
| `EtcdWalFsyncSlow` | warning | WAL fsync p99 over 0.5 s for 10 minutes (etcd wants under 10 ms) | the host's disk and I/O pressure; a thrashing host |
| `EtcdWalFsyncVerySlow` | critical | over 1 s: leader elections follow | as above |
| `EtcdBackendCommitSlow` | warning | backend commit p99 over 0.25 s for 10 minutes | as above |
| `PodContainerRestarted` | warning | a container restarted in the last 15 minutes, with its last termination reason | `kubectl describe pod`; `kubectl logs --previous` |
| `PodTerminatingStuck` | warning | a pod deleted over 10 minutes ago is still there (5 minutes) | its node (down?) and its finalizers |
| `WorkloadReplicasUnavailable` | warning | a Deployment or StatefulSet short of replicas for 15 minutes | `kubectl get pods` of the workload; Pending pods and why |
| `KubernetesMemoryNotN1` | warning | the pods' memory would not fit on the nodes left after losing the largest one (30 minutes) | `kubectl describe nodes` (Allocated resources); lower requests or add memory |
| `KubernetesMemoryNotN1ByUse` | warning | the same question by observed use: the containers' working set exceeds the nodes left after losing the largest one (one hour: it sits within 2 % of its threshold and must not flap); fires while requests still fit (#717), and is expected to fire at rollout (16.2 GiB used against 15.9 GiB). It errs low by the memory used outside pods (k3s, etcd, the OS) and high by the DaemonSet pods, which are counted although they do not move | the Kubernetes dashboard's Memory row; the namespaces and pods that grew; set requests to what they use |
| `ContainerOomKilled` | warning | cAdvisor counted a kill by the kernel in a container's cgroup in 10 minutes (`container_oom_events_total`). A child process's kill is expected to count (it restarts nothing, so `PodContainerRestarted` never sees it), not yet observed here. A main process's kill restarts the container and its counter starts again as a new series, whose first sample is not counted: that kill is `PodContainerRestarted`'s | `kubectl describe pod`; the container's memory on the Kubernetes dashboard; raise the limit or find the growth |
| `ContainerMemoryNearLimit` | warning | a container at 90 % of its memory limit for 15 minutes while its node's memory pressure is over 10 % (`MemoryStalling`'s threshold); the node's pressure, not the container's (not collected) | as above, before the kill |
| `NodePreferenceReturnStale` | warning | the descheduler (return to the preferred node) has not completed a run in an hour, or never an hour after its creation, while not suspended (30 minutes); its log rule `NodePreferenceEvictionsRepeated` (log-alerts.yml): one workload evicted 3 times in 6 hours | `kubectl -n kube-system logs job/<last> -c gate`, then `-c descheduler`; [node preferences](/docs/guides/k3s-node-preferences-and-the-return-to-the-preferred-node) |
| `KubernetesMetricsSourceMissing` | warning | an in-cluster source (`kube-state-metrics`, `etcd`, `cilium`, `kubelet`, `cadvisor`) gave nothing for 5 minutes | `kubectl -n monitoring get pods`; the table below says which alerts are blind meanwhile |
| `PostgreSQLTimelineChanged` | warning | doku-pg moved to a new timeline in the last 30 minutes (failover or switchover) | `make postgresql-status`; after an unplanned failover take a backup (below) |
| `AutomationJobUnobserved` | warning | `netbox-autosync` or `wiki-publication` reported no success in seven days, or never | `systemctl --user status netbox-autosync.timer` on the orchestration host (agent-compute-01); the Windmill schedule |

Changed: `MemoryPressure` (under 8 % for 15 minutes) is replaced by the two available-memory levels. `HostSilent`
and `ProxmoxHostSilent` look back seven days instead of one hour, so they fire for as long as the host is silent, up
to a week. `PodRestarting` is unchanged: more than 3 restarts in 30 minutes, a crash loop; a single restart is
`PodContainerRestarted`. Pending pods stay with `PodNotReady` (15 minutes). `PostgresNoPrimary`,
`PostgresMemberMissing` and the counting rules also fire when nothing reports (below).

**A host stopped on purpose and kept** (#764) is declared in `services/parked-hosts.yaml` (its name, since when,
why): `HostSilent` leaves it out by name, and **`ParkedHostReporting`** (warning, 15 minutes) fires when it sends
metrics again, which means it was started by mistake or its parked state is over: remove its entry, or stop it. The
patch report leaves it out too ([operating-system patching](/docs/guides/operating-system-patching#parked-hosts)). Today:
`mgmt-control-01`, stopped since 2026-12-20 and deleted on 2026-12-29; its entry goes after 2027-01-05, when
`HostSilent` no longer sees its last metrics. A host is parked in a reviewed change
and the rules applied (`make observability-configure`); a silence is for an outage, not for a host that stays off.

**A silent host that comes back, or never does.** A disposable VM (label `lifecycle="disposable"`) is never counted.
A guest rebuilt under the same name: `HostSilent` resolves at the first evaluation after its first new sample (the
gap stays in the history, `lag()` reads the newest sample). A guest renamed or retired keeps its old name in alert
for up to seven days: silence it on the VM itself, the network
only reads Alertmanager ([below](#what-the-network-may-ask-503)); expected: `{"silenceID":"..."}`:

```bash
ssh debian@192.168.0.55 "curl -sS -X POST -H 'Content-Type: application/json' http://127.0.0.1:19093/api/v2/silences -d @-" <<EOF
{
  "matchers": [{"name": "alertname", "value": "HostSilent", "isRegex": false, "isEqual": true},
               {"name": "instance", "value": "OLD-NAME", "isRegex": false, "isEqual": true}],
  "startsAt": "$(date -u +%FT%TZ)", "endsAt": "$(date -u -d '+7 days' +%FT%TZ)",
  "createdBy": "operator", "comment": "OLD-NAME retired"}
EOF
```

**Thresholds.** Memory: on 2026-12-07 k3s-server-03 sat at 13-15 % for almost two hours before thrashing; 15 %
averaged warns early enough to move a workload, 10 % is where, without swap, reclaiming the page cache becomes the
thrashing. PSI says the thrashing itself whatever the figure. etcd: the etcd project's mixin
(`etcd-io/etcd` `contrib/mixin/alerts/alerts.libsonnet`, read 2026-12-07): `etcdNoLeader` 1 minute critical,
`etcdHighNumberOfLeaderChanges` 4 in 15 minutes, `etcdHighFsyncDurations` 0.5 s warning and 1 s critical for 10
minutes, `etcdHighCommitDurations` 0.25 s, `etcdInsufficientMembers` under a quorum for 3 minutes critical.

**N-1 memory.** Demand is the memory requested by every Pending or Running pod
(`kube_pod_container_resource_requests` times `kube_pod_status_phase`), plus the working set
(`container_memory_working_set_bytes`) of each container that requests nothing; capacity is
`sum(kube_node_status_allocatable) - max(kube_node_status_allocatable)` (memory). The capacity is allocatable, not
the node's memory: it follows the kubelet's reserved memory and eviction threshold by itself (TASK-115; the servers
are 8, 12 and 8 GiB since 2026-12-07 14:19 UTC, so the largest one lost is the 12 GiB server). Until the
reservation is set, memory used outside pods (k3s, etcd, the OS) counts as free. It cannot see placement (the sum
may fit while no single node does), limits above requests, or pods that cannot move (local volumes, node affinity).

## Memory: what each figure means (#717)

Every board, the Homepage header and these alerts use five terms (the Kubernetes dashboard's *Terms* panel says the
same):

| Term | Means | Where |
|---|---|---|
| allocated | memory set aside, not necessarily used | a pod's request (`KubernetesMemoryNotN1`); a Proxmox guest's configured memory (Homepage's *Allocated*) |
| observed use | what the processes hold, cache that can be dropped excluded | a node: MemTotal - MemAvailable; a container: its working set (`KubernetesMemoryNotN1ByUse`) |
| estimated available | what the kernel could hand out without swapping | MemAvailable (`MemoryAvailableLow`, Homepage's *Available*); TrueNAS: available plus the ZFS cache (ARC), an upper bound |
| cache | page cache and buffers, mostly reclaimable | neither used nor free |
| pressure | share of time tasks waited for memory (PSI some) | `MemoryStalling`, `MemoryThrashing`, `ContainerMemoryNearLimit` |

What misled before: Proxmox shows a VM without ballooning near 100 % once the guest has touched its memory (host
commitment, not the guest's use); the namespace and top-pod panels summed the pod-level cgroup series with its
containers (Penpot read 2991 MiB for 1827): they select `container!=""` now; Homepage's *Free* was available
memory, not room to start a guest (room is *Total* minus *Allocated*); TrueNAS counts its ARC as used; ci-runner-01,
ci-runner-02 and validation-01 were missing from *Virtual machines* (other jobs, scraped by the observability VM).
Not collected, so not shown: container rss, cache and fault series, per-container pressure, guests without an agent
(the operator's list on #717).

One container kill can raise three alerts: `HostOomKill` (the node's kernel counter counts cgroup-limit kills too),
`ContainerOomKilled` (the container's cgroup) and, when the main process was killed, `PodContainerRestarted`. They
say the same event at three levels; no inhibition holds one for another, so read them together. The Kubernetes
dashboard's *One node lost* graph shows both N-1 comparisons as the rules make them: the requests line adds the
working set of containers that request nothing, as `KubernetesMemoryNotN1` does; the *Allocated (requests)* figure is
the requests alone.

## One cause, one alert

Alerts of one name already go out as one Discord message. Alertmanager's `inhibit_rules` hold the consequences of a
cause that is already alerting; held alerts stay visible in Alertmanager and are sent if they outlast the cause:

- `ProxmoxHostSilent` holds only the pure redundancy warnings, while any Proxmox host is silent:
  `LanDnsNotRedundant`, `EdgeNotRedundant`, `CiliumNodeUnreachable`, `KubernetesControlPlaneDegraded`,
  `EtcdMembersMissing`. The hold cannot be scoped to the silent host's guests: the hosts export no series that names
  their guests (their agent reads the host's own kernel), a down host sends nothing, and a static label would go
  stale when a guest moves. So it holds only what has a never-held critical for the second failure on another host:
  `LanDnsDown`, `EdgeDown`, `KubernetesNodesLost`, `EtcdQuorumAtRisk`. Never held: every alert that names a guest, a
  node, a pod or a member (`HostSilent`, `KubernetesNodeNotReady`, `PostgresMemberMissing`, `CiliumAgentDown`, the
  pod alerts; five `HostSilent` for five guests are one message) and every critical. On 2026-12-07 at 13:28 this lets
  through `HostSilent` for k3s-server-03, `KubernetesNodesLost`, `EtcdQuorumAtRisk` and the memory alerts of
  k3s-server-03 while pve-core is down (`tests/observability.py`, `fixture_rules`).
- The critical level holds the warning of the same thing: `MemoryAvailableCritical` holds `MemoryAvailableLow` and
  `MemoryThrashing` holds `MemoryStalling` (same `instance`), `EtcdWalFsyncVerySlow` holds `EtcdWalFsyncSlow` (same
  `node`), `EtcdQuorumAtRisk` holds `EtcdMembersMissing`, `KubernetesNodesLost` holds
  `KubernetesControlPlaneDegraded`, `PostgresSingleMember` holds `PostgresMemberMissing`, `EtcdNoLeader` holds
  `EtcdLeaderChangesFrequent`.
- `KubernetesMetricsSourceMissing` for `kube-state-metrics` holds `KubernetesControlPlaneDegraded` (no Ready series
  reads 0 of 3: the source alert says why) and `RenovateUnobserved` (no series of the Renovate CronJob, TASK-131).
- `KubernetesApiDown` holds `KubernetesApiServerNotAnswering`; `KubernetesNodeNotReady` holds `CiliumAgentDown` of
  the same `node`; `PodRestarting` holds `PodContainerRestarted` of the same pod; `OpenProjectWorkerUnavailable`
  holds `WorkloadReplicasUnavailable` of the same Deployment.
- Accessibility (TASK-104): `EdgeDown` holds `AccessNotAsDeclared`, `AccessCertificateExpiring`, `AccessSlow` and
  `AuthentikSignInUnavailable` of the names behind the edge (`door="edge"`) and, directly, the `AccessNotAsDeclared`
  of every sign-in name (their chain ends at `auth.doku-lab.net`, through the edge, whatever their door: Alertmanager's
  documentation does not say that an inhibited alert still inhibits, although its inhibitor caches every source
  alert, `inhibit/inhibit.go`); `ClusterIngressDown` those behind k3s's ingress (`door="cluster"`); neither holds
  `AccessDnsAnswerChanged` (the DNS probes go through no door). `LanDnsDown` holds all of them;
  `AuthentikSignInUnavailable` the `AccessNotAsDeclared` of every sign-in name and of `auth.doku-lab.net`'s own
  machine paths; `HostSilent` and `ProxmoxHostSilent` the `AccessNotAsDeclared` of a name that is that host
  (`monitored` in `ansible/vars/dns.yml`, carried as `instance`; the card and the board still count it as failed);
  `EdgeCertificateExpiring` the edge's `AccessCertificateExpiring`. An outage of the edge, of Authentik or of a
  Proxmox host is one alert (`tests/access.py` checks both readings of the inhibition), once it has settled: when a
  Proxmox host stops, its name's `AccessNotAsDeclared` fires about a minute before `ProxmoxHostSilent` does and is
  delivered once in between.

## Accessibility (TASK-104)

Each user-facing name, as a person or a machine meets it: what it is declared to be in `ansible/vars/dns.yml`
(`access`), probed every minute from infra-observability-01 through the LAN's DNS and the name's front door
([tracing a failed request](/docs/guides/tracing-a-failed-request#synthetic-access-checks-task-104)). The labels `host`,
`access`, `door` (edge, cluster, direct) and `path` say which name and what was expected.

| Alert | Severity | Means | Read first |
|---|---|---|---|
| `AccessNotAsDeclared` | warning | a name or machine path has not answered as declared for 5 minutes; the value is its last HTTP status (0: no answer, TLS, a redirect loop; 200 on a page: it ended on Authentik's sign-in; 200 on a sign-in name: it ended elsewhere; 30x on a machine path: a redirect) | the accessibility dashboard's row, then the access lines of [tracing a failed request](/docs/guides/tracing-a-failed-request) |
| `AuthentikSignInUnavailable` | critical | `https://auth.doku-lab.net` does not lead to Authentik's sign-in page for 5 minutes: nobody signs in anywhere | `docker compose ps` and `docker compose logs server` in `/opt/authentik` on infra-identity-01; the edge's route `auth` |
| `ClusterIngressDown` | critical | 192.168.0.45:443 accepts no connection for 2 minutes: every name of an application in k3s is down | Traefik's pods in `kube-system`, kube-vip, `KubernetesApiDown` |
| `AccessCertificateExpiring` | warning, daily | a certificate served through a front door ends within 14 days (one alert per door; sign-in chains not counted: their last hop is Authentik's, at the edge) | edge: `make edge-status`; cluster: cert-manager's Certificate |
| `AccessDnsAnswerChanged` | warning, daily | the LAN's DNS has not answered a name with exactly its declared address for 10 minutes | `dig @192.168.0.20 <name>`; `make dns-configure` restores Git's answers |
| `AccessSlow` | warning, daily | a name answers as declared but took over 3 s on average for 15 minutes | the dashboard's answer time; the backend's own metrics |

Retired names (Plane) and names that are not operational (PBS while it is installed, dropper) are not probed: no
alert can come from them, and the dashboard lists them as such.

## Kubernetes alerts with kube-state-metrics down

A rule on a series that is gone is silent, not firing. `KubernetesMetricsSourceMissing` names the source; meanwhile:

| Alert | Works without kube-state-metrics? |
|---|---|
| `KubernetesApiDown` | yes (probe from the observability VM) |
| `KubernetesApiServerNotAnswering` | yes (probe) |
| `K3sServiceRestarted` | yes (each server's agent) |
| `K3sServiceNotActive` | yes (agent) |
| `KubernetesNodeNotReady` | no |
| `KubernetesControlPlaneDegraded` | no (held by the source alert, which says why) |
| `KubernetesNodesLost` | partly: the agents' half works, the Ready half is blind |
| `EtcdNoLeader` | yes (etcd, scraped by the cluster's collector) |
| `EtcdLeaderChangesFrequent` | yes (etcd) |
| `EtcdMembersMissing` | yes (etcd) |
| `EtcdQuorumAtRisk` | yes (etcd) |
| `EtcdWalFsyncSlow` | yes (etcd) |
| `EtcdWalFsyncVerySlow` | yes (etcd) |
| `EtcdBackendCommitSlow` | yes (etcd) |
| `PodRestarting` | no |
| `PodContainerRestarted` | no |
| `PodNotReady` | no |
| `PodTerminatingStuck` | no |
| `WorkloadReplicasUnavailable` | no |
| `KubernetesMemoryNotN1` | no |
| `KubernetesMemoryNotN1ByUse` | no (allocatable is kube-state-metrics') |
| `ContainerOomKilled` | yes (cadvisor) |
| `ContainerMemoryNearLimit` | no (the limit is kube-state-metrics') |
| `NodePreferenceReturnStale` | no |
| `KubernetesMetricsSourceMissing` | yes: it is the alert for it |
| `OpenProjectWorkerUnavailable` | no |
| `OpenProjectSeederFailed` | no |
| `PenpotMetricsMissing` | no (it asks for the Deployment first) |
| `PenpotAssetsCopyStale` | no |
| `PenpotAssetsVerifyStale` | no |
| `PenpotAssetsVerifyFailed` | no |
| `PenpotAssetsCopySuspended` | no |
| `PenpotAssetsCopyUnobserved` | no (it asks for the Deployment first) |
| `PenpotAssetsCopyFiguresMissing` | no (it asks for the Deployment first) |
| `VolumeAlmostFull` | yes (kubelet) |
| `CiliumAgentDown` | yes (Cilium) |
| `CiliumNodeUnreachable` | yes (Cilium) |
| `CiliumMapAlmostFull` | yes (Cilium) |
| `CiliumPolicyDrops` | yes (Cilium) |

The etcd, kubelet, cadvisor and Cilium series come through the cluster's own collector (Alloy in k3s): with it down,
every rule here except the probes and the agents' `k3s.service` rules is silent, and `KubernetesMetricsSourceMissing`
fires for each source.

## Other gaps read during the review

- **AutomationJobStale** (`time() - last success > 30 minutes`, last success over seven days) covers the jobs that
  push: `wiki-publication` (status and success) and `netbox-autosync` (success
  only, from the unit's `ExecStartPost`: a failed run pushes nothing and shows as stale after 30 minutes, two missed
  runs of the 15-minute timer). A job that never ran has no series, and one silent for seven days leaves the window:
  `AutomationJobUnobserved` names the jobs expected to report (the NetBox sync and the wiki publication) and fires in
  both cases.
- **RemoteControlServerFailed** (#697) covers a Remote Control server under systemd (`claude-rc@<project>`) that
  systemd stopped restarting: user units are neither in the node exporter's systemd collector nor in the
  workstation's shipped journal, so the unit's failure handler pushes `homelab_remote_control_failed` and the next
  successful start pushes 0 ([Remote Control under systemd](/docs/guides/claude-rc#when-something-is-wrong)). Beside it since #1065: **RemoteControlNotReady** (no process, signed
  out or not connected for 10 minutes), **RemoteControlCheckSilent** and **RemoteControlConversationLost**.
- **PostgreSQL backups and a failover.** The `PostgreSQLBackup*` and `PostgreSQLWAL*` rules take the newest value
  over the members, and only the primary reports archiving (a standby writes no archiver series), so a new archiving
  member or timeline makes none of them fire falsely; after a failover the new primary has no archiver series until
  its next metrics run (up to 10 minutes), during which the archive rules are silent. What none sees is the hole an
  unplanned failover leaves ([PostgreSQL backups](/docs/guides/postgresql-backups), "An unplanned failover leaves a gap"):
  `PostgreSQLTimelineChanged` now says the timeline moved, so the backup that closes the hole is not forgotten
  (`make postgresql-backup-now POSTGRESQL_BACKUP_NOW_APPROVED=yes POSTGRESQL_BACKUP_TYPE=diff`). Not verified:
  whether `increase(pgbackrest_archive_failed_count[6h])` (`PostgreSQLWALArchiveRetrying`) counts the whole counter
  of a member that becomes primary again with an old non-zero `failed_count`; read it after the next switchover.

## Collection and deployment

- kube-state-metrics' allow-list (`services/observability/kube-state-metrics.yaml`) adds
  `kube_pod_container_resource_requests`, `kube_node_status_allocatable`,
  `kube_pod_container_status_last_terminated_reason` and `kube_pod_deletion_timestamp`. Argo CD syncs it from `main`
  (application `monitoring`): kube-state-metrics' pod is replaced once.
- The agent (`ansible/roles/alloy_agent`) adds the `vmstat` collector limited to `oom_kill` on every host, and on the
  k3s servers only (`k3s_cluster`) the `systemd` collector limited to `k3s.service` with its restart counter:
  `make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes` (VMs; restarts Alloy on each) and
  `make observability-hosts` (Proxmox hosts). k3s itself is not touched: no server flag changes, no rolling restart.
- The observability VM's collector (`services/observability/infrastructure.alloy`, deployed with the agents on
  `infra-observability-01`) probes `https://192.168.0.45:6443/readyz` and each server's `:6443/readyz` every 15 s
  (module `k3s_api`, 200 or 401 is an answer).
- Rules and inhibitions: `make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes` (restarts vmalert and
  Alertmanager; pending `for` timers start again). The new rules file is first checked by the pinned vmalert's dry run
  (`validate:` on the task "Copy the alert rules"): vmalert does not start with a file it cannot load, and then no
  alert is evaluated. A file that fails stops the play at that task (`failed to validate`, with vmalert's message);
  the deployed file and the running vmalert stay as they were, and no restart happens.

## What the network may ask (#503)

Loki, Alertmanager and vmalert have no sign-in, and Loki ends when anybody loads `/ingester/shutdown`, through Grafana's
data source too. So only the container `gate` publishes their ports (3100, 9093, 8880), and Grafana asks Loki through it. It
passes the calls listed in `ansible/roles/observability/templates/gate-routes.yml.j2`, by method and exact path: writing and
querying logs, reading rules and alerts, `/metrics`, readiness. Everything else is 404. Loki also refuses every deletion
request (`deletion_mode: disabled`); the 7 days of retention go on. Which machines may connect at all stays the VM's
firewall (`observability_clients`).

An administrator uses the whole interfaces on the VM: Loki on `127.0.0.1:13100`, Alertmanager on `127.0.0.1:19093`. A
query of Grafana or a new tool that gets 404 needs its path in that file, in a reviewed change.

## The workstation's agent (TASK-120)

The operator's workstation `agent-compute-01` (since 2026-12-20; group `agent_compute`, #595) runs the same role
(`ansible/roles/alloy_agent`, with the workstation filtering `mgmt-control-01` had),
writing straight to the observability VM (`192.168.0.55:8428` and `:3100`, like the edge pair: the edge's sources do
not include the workstation). Its row is **Workstation (agent-compute-01)** at the bottom of the dashboard
*Virtual machines*: CPU and memory pressure, swap in use, load per CPU. The Homepage card *Management
Workstation* went with `mgmt-control-01`: `agent-compute-01` gets a card only with the operator's approval (`NO_CARD`, #829).

- Collected: the node exporter's host metrics, as on every host (`alloy_agent_collectors`), but no filesystem
  of type FUSE and nothing mounted below `/home`, `/media` or `/srv/agent-work` (an account chooses those paths, and
  they would become labels). Of tmpfs, `/tmp` only (TASK-125: the sessions' scratch, alert `TmpfsFilling`); `/run`,
  `/run/user/<uid>` and `/dev/shm` are dropped, the reasons in the role's defaults
  (`alloy_agent_workstation_tmpfs_mountpoints`); the other hosts measure no tmpfs. Of the system journal, by allow-list (`alloy_agent_journal_units` and the reasons
  beside it in the role's defaults), from the agent's first start on (no history): the kernel's own messages (OOM
  killer, filesystem and disk errors: facility 0 and identifier `kernel` only, since user space writes through
  `/dev/kmsg` too), `ssh`, the package updates, journald, `systemd-oomd`, the filesystem checks, `smartmontools`,
  `fstrim`, Alloy's own warnings and errors; and systemd's own state changes (units started, stopped, failed, their
  CPU), rebuilt from their structured fields only (`unit=… job=… result=… exit=… cpu_nsec=…`), never systemd's text.
- What those lines can still name, so the operator knows: a rebuilt `unit=` can carry a mount path (mount, automount
  and swap units are named after their path), a disk's serial number (device units) or a name the caller of
  `systemd-run --unit=` chose. sshd's lines carry user names, source addresses and key fingerprints, and an "Invalid
  user" line can carry a password typed into the user-name prompt. The kernel's lines can carry program names,
  cgroup paths and an occasional executable path (OOM reports, segfaults), never a command line; `systemd-oomd`
  names the cgroups of desktop applications.
- Not collected: any user's journal or user unit, any entry from an account at uid 1000 or above, `sudo`, `su` and
  `pkexec` lines wherever they come from, the merge gate's and the workers' output, the desktop (`gdm`, `xrdp`,
  applications, the terminal), cron, every other system unit, audit records, systemd's or journald's lines written
  to `/dev/kmsg`, Alloy's lines below warning; no process collector, no command line. A line of systemd's not in the
  rebuilt form, or still in the journal's JSON form, is dropped before the redaction. The `alloy` account is in
  `systemd-journal` only there, not `adm` (which reads `/var/log/auth.log`).
- Not available without a new component: CPU and memory per unit (`dokulab-workers.slice`, `merge-gate-*`). The node
  exporter reads the host, not cgroups; Alloy's built-in `prometheus.exporter.cadvisor` would give them (with
  container and cgroup names, no command lines) and is not added. The gate report keeps recording each unit's CPU
  (TASK-118).

The lead, on the workstation (installs the pinned Alloy package and its configuration, restarts only Alloy; the
rules first, so the two alerts exist when the metrics arrive):

```
make observability-configure OBSERVABILITY_CONFIGURE_APPROVED=yes
make observability-agent-compute OBSERVABILITY_AGENT_COMPUTE_APPROVED=yes
```

Before applying, whether systemd has already written to `/dev/kmsg` on this host (the lines the kernel rule now
leaves out): `journalctl _TRANSPORT=kernel SYSLOG_IDENTIFIER=systemd --since -30d | head`.

First reads after the apply (review 120, the lead's checklist; in each, `S` stands for
`{job="journal",instance="mgmt-control-01"}`), in Grafana *Explore*:

| What it shows | Query or command | Expected |
|---|---|---|
| Which units are shipped | `sum by (unit, level) (count_over_time(S[12h]))` | only the listed units, `init.scope`, and no unit (kernel) |
| systemd's lines arriving as kernel lines (finding 1) | <code>&#123;job&#61;&#34;journal&#34;&#44;instance&#61;&#34;mgmt&#45;control&#45;01&#34;&#44;unit&#61;&#34;&#34;&#125; &#124;&#126; &#34;&#94;&#40;Started&#124;Starting&#124;Stopped&#124;Stopping&#124;Finished&#124;Reached&#124;Created&#124;Removed&#124;Mounted&#124;Reloading&#41; &#34;</code> | nothing |
| systemd lines not in the rebuilt form | <code>&#123;job&#61;&#34;journal&#34;&#44;instance&#61;&#34;mgmt&#45;control&#45;01&#34;&#44;unit&#61;&#34;init&#46;scope&#34;&#125; &#33;&#126; &#34;&#94;unit&#61;&#91;&#94; &#93;&#43;&#40; &#40;job&#124;result&#124;unit&#95;result&#124;exit&#124;status&#124;cpu&#95;nsec&#41;&#61;&#91;&#94; &#93;&#42;&#41;&#42;&#36;&#34;</code> | nothing |
| Anything that looks like a command line or raw JSON | <code>S &#124;&#126; &#34;&#40;&#63;i&#41;COMMAND&#61;&#124;sudo &#124;claude&#45;worker&#124;secrets&#92;&#92;&#46;py&#124;&#95;CMDLINE&#124;&#92;&#92;&#92;&#34;&#95;&#91;A&#45;Z&#93;&#43;&#92;&#92;&#92;&#34;&#58;&#124;&#47;srv&#47;agent&#45;work&#124;&#47;home&#47;&#124; &#45;&#45;&#91;a&#45;z&#93;&#34;</code> | read every hit |
| Something secret-shaped reached the redaction | <code>S &#124;&#61; &#34;&#60;redacted&#62;&#34;</code> | nothing |
| Alloy debug lines | <code>&#123;job&#61;&#34;journal&#34;&#44;instance&#61;&#34;mgmt&#45;control&#45;01&#34;&#44;unit&#61;&#34;alloy&#46;service&#34;&#125; &#124;&#126; &#34;level&#61;debug&#34;</code> | nothing |
| The drop rules work at all | `sum(count_over_time(S[1h]))`, against <code>journalctl &#45;&#45;since &#45;1h &#124; wc &#45;l</code> on the host | Loki a small fraction; a similar number means the drops are not working |
| Metric names | `count by (__name__) ({instance="mgmt-control-01"})` | no `node_processes_*` or `namedprocess_*` |
| Mount labels (finding 3) | `count by (mountpoint, fstype) (node_filesystem_size_bytes{instance="mgmt-control-01"})` | no paths under `/home` or `/srv/agent-work` |

Also `journalctl -u alloy -p warning -n 50` on the workstation for write errors. Then:

- the unit: `systemctl status alloy` (active);
- the field names: `{job="journal", instance="mgmt-control-01", unit="init.scope"}` shows `unit=… job=…` lines
  while a unit starts (the next gate run); none means the fields are named otherwise and systemd's lines are dropped,
  which loses information but leaks nothing;
- the dashboard row: four panels with one series each;
- tmpfs (TASK-125): `count by (instance, mountpoint) (node_filesystem_size_bytes{fstype="tmpfs"})` lists
  `mgmt-control-01` with `/tmp` only, and the one other instance that already exported tmpfs before: if that one has a
  `/tmp` tmpfs, `TmpfsFilling` covers it too;
- the disks: `max_over_time((1 - node_filesystem_avail_bytes{instance="mgmt-control-01"} /
  node_filesystem_size_bytes{instance="mgmt-control-01"})[1h:])` by mount: `/` about 53 %, `/tmp` its scratch;
  `DiskFillingUp`, `DiskAlmostFull` and `TmpfsFilling` inactive on every host in vmalert after the first hour (none
  of the 39 filesystems read on 2026-12-07 was above 60 %; a new one firing is a disk to look at, not noise to tune);
- the two alerts' state: `CpuPressureHigh`, `CpuSaturated`, `SwapFilling` and `SwapNearlyFull` inactive in vmalert
  (Grafana *Alerting* or Alertmanager); during the next merge gate, the CPU pressure panel's peak, which says
  whether the root's PSI includes the gate unit's throttling (TASK-118 measured 79 % for the unit, 2.5 % for the
  user slice).

## The Penpot design sessions (#762)

The group `penpot-sessions` reads what `penpot-session-metrics` writes on agent-compute-01 every minute, one series per
session key ([Monitoring](/docs/guides/penpot-agent-sessions#monitoring)). An idle or never started session fires nothing.

| Alert | Fires | First look |
|---|---|---|
| `PenpotSessionReadinessFailing` | three readiness failures in 30 minutes (starts, restores, repairs) | `penpot-session status <key>`; `journalctl -u penpot-session@<key>` |
| `PenpotSessionSignInRefused` | Penpot refused the identity's sign-in within the hour | the stored password, the identity's state |
| `PenpotSessionRestartLoop` | systemd's start limit (five starts in 10 minutes) | the unit's log, then `systemctl reset-failed` |
| `PenpotSessionUnitFailed` | the unit failed for 5 minutes, not at the start limit | exit 78 or 243: a configuration or credential error |
| `PenpotSessionMemoryNearLimit` | above 90 % of `MemoryMax` for 10 minutes | fewer tabs; the limits with the VM's memory |
| `PenpotSessionCredentialsMissing` | fewer than three credential files for 15 minutes | step 1 of the session guide under the store's wrapper |
| `PenpotSessionMetricsStale` | the reader's file older than 10 minutes | `systemctl status penpot-session-metrics.timer` |
| `PenpotSessionMetricsFailing` | the reader writes, but systemd did not answer for every registered session, for 15 minutes (a host slice without a cgroup is not a failure) | `journalctl -u penpot-session-metrics.service` |
| `PenpotSessionMetricsAbsent` | no reader series from agent-compute-01 for 15 minutes | the timer installed (step 1 of the session guide), Alloy reading the directory |

## Safe delivery test

Proves that a new rule reaches Discord through the existing route, touching no workload: a synthetic
`node_vmstat_oom_kill` for an instance that does not exist, pushed to VictoriaMetrics' import API, fires
`HostOomKill`; deleting the series resolves it. Run on agent-compute-01 (the VM's firewall admits it), after
`make observability-configure`; needs `curl` and `jq`.

Deleting needs the key of the metrics database's administrative calls (#503). It is made on infra-observability-01 and
stays there, readable by root alone (`/opt/observability/victoria-metrics-admin.key`): deletion, snapshots, forced merge
and flush, `/flags`, `/config` and the profiler answer 401 without it; writing, queries and `/metrics` need none. The
function below deletes from that host, without showing the key; define it before either test. A lost key: remove the
file, rerun `make observability-configure`; if that run fails before its end, restart the container by hand, or the old key
stays in force.

```bash
vm_delete() {  # vm_delete 'match[]={...}': prints 204
  ssh debian@192.168.0.55 "sudo sh -c 'printf \"data-urlencode = \\\"authKey=%s\\\"\n\" \"\$(cat /opt/observability/victoria-metrics-admin.key)\" | curl -sS -o /dev/null -w \"%{http_code}\n\" -K - --data-urlencode \"\$1\" http://127.0.0.1:8428/api/v1/admin/tsdb/delete_series' _ '$1'"
}
```

```bash
VM=http://192.168.0.55
# 1. The rule is loaded.                                                       expected: 1
curl -sS "$VM:8880/api/v1/rules" | jq '[.data.groups[].rules[] | select(.name == "HostOomKill")] | length'
# 2. A counter at 0, then at 1 a minute later.                                 expected: 204, then 204
curl -sS -o /dev/null -w '%{http_code}\n' --data-binary 'node_vmstat_oom_kill{instance="alert-delivery-test",job="delivery-test"} 0' "$VM:8428/api/v1/import/prometheus"
sleep 60
curl -sS -o /dev/null -w '%{http_code}\n' --data-binary 'node_vmstat_oom_kill{instance="alert-delivery-test",job="delivery-test"} 1' "$VM:8428/api/v1/import/prometheus"
# 3. VictoriaMetrics sees the increase.                                        expected: 1
curl -sS "$VM:8428/api/v1/query" --data-urlencode 'query=increase_prometheus(node_vmstat_oom_kill{instance="alert-delivery-test"}[10m])' | jq -r '.data.result[0].value[1]'
# 4. Within a minute vmalert fires it and Alertmanager holds it.               expected: firing, then: HostOomKill active
sleep 60
curl -sS "$VM:8880/api/v1/alerts" | jq -r '.data.alerts[] | select(.labels.instance == "alert-delivery-test") | .state'
curl -sS -G "$VM:9093/api/v2/alerts" --data-urlencode 'filter=instance="alert-delivery-test"' | jq -r '.[] | .labels.alertname + " " + .status.state'
# 5. Discord, within 30 s (group_wait): "[FIRING:1] HostOomKill warning" with "The kernel of alert-delivery-test killed 1 process(es) ..."
# 6. Removal: the synthetic series and the ALERTS series vmalert wrote for it.  expected: 204
vm_delete 'match[]={instance="alert-delivery-test"}'
# 7. Within about 6 minutes (next evaluation, then group_interval): "[RESOLVED] HostOomKill" in Discord, and  expected: 0
curl -sS -G "$VM:9093/api/v2/alerts" --data-urlencode 'filter=instance="alert-delivery-test"' --data-urlencode 'active=true' | jq length
```

If step 4 shows the alert but Discord stays silent, the route is broken (`docker compose logs alertmanager` on the
VM); if step 1 prints 0, the rules are not deployed.

**The critical path.** A critical alert takes Alertmanager's `severity="critical"` sub-route (repeated every hour).
The same test with `EtcdNoLeader` (`for: 1m`): a member that does not exist, `node="alert-delivery-test"`, reporting
no leader. `job="etcd"` is needed because the rule selects it; no other rule reads `etcd_server_has_leader`, and
`EtcdNoLeader` holds only `EtcdLeaderChangesFrequent` (a real one would wait the few minutes of the test).

```bash
VM=http://192.168.0.55
# 1. Loaded.                                                                    expected: 1
curl -sS "$VM:8880/api/v1/rules" | jq '[.data.groups[].rules[] | select(.name == "EtcdNoLeader")] | length'
# 2. Three samples a minute apart (the rule wants two evaluations in a row).    expected: 204 three times
for i in 1 2 3; do curl -sS -o /dev/null -w '%{http_code}\n' --data-binary 'etcd_server_has_leader{job="etcd",node="alert-delivery-test"} 0' "$VM:8428/api/v1/import/prometheus"; sleep 60; done
# 3. vmalert fires it, Alertmanager holds it.                                   expected: firing, then: EtcdNoLeader critical active
curl -sS "$VM:8880/api/v1/alerts" | jq -r '.data.alerts[] | select(.labels.node == "alert-delivery-test") | .state'
curl -sS -G "$VM:9093/api/v2/alerts" --data-urlencode 'filter=node="alert-delivery-test"' | jq -r '.[] | .labels.alertname + " " + .labels.severity + " " + .status.state'
# 4. Discord: "[FIRING:1] EtcdNoLeader critical", "The etcd member on alert-delivery-test has no leader ..."
# 5. Removal.                                                                   expected: 204, then within about 6 minutes [RESOLVED] and 0
vm_delete 'match[]={node="alert-delivery-test"}'
curl -sS -G "$VM:9093/api/v2/alerts" --data-urlencode 'filter=node="alert-delivery-test"' --data-urlencode 'active=true' | jq length
```

**Kept out of dashboards.** No dashboard reads `node_vmstat_oom_kill` or `etcd_server_has_leader`
(`tests/observability.py` fails if one starts to), so the synthetic series never appears on a panel; they carry
`instance` or `node` `alert-delivery-test` (a name no host has) and `job="delivery-test"` where the rule allows it,
and `delete_series` removes them from the history as well, with the `ALERTS` series vmalert wrote for them.

## The platform's own metrics (#426)

The observability VM reports on itself. `services/observability/infrastructure.alloy` (block "observability
self-metrics", the VM's agent only) reads the six components once a minute, each through an allow-list of metric
names; nothing new runs and no port is opened: VictoriaMetrics scrapes nothing, the agent does.

| Component | Read at | job | Kept | Series (estimate) |
|---|---|---|---|---|
| VictoriaMetrics | `127.0.0.1:8428` | `victoria-metrics` | rows received and ignored, new and active series, slow and concurrent queries, data size, free disk, the query-duration summary (p50 and p97, six series) | 50 (read live: the hour's metric ids once) |
| vmalert | `127.0.0.1:8880` | `vmalert` | iterations and missed ones per group, execution, remote-write and notification errors | 37 (read live) |
| Alertmanager | `127.0.0.1:9093` | `alertmanager` | alerts by state, notifications sent and failed for the configured integration only (`discord`: the binary knows many more, 252 series for one receiver), config reload | 12 |
| Loki | `127.0.0.1:3100` | `loki` | lines and bytes received, lines discarded, streams, the ruler's evaluations (`loki_prometheus_rule_*`) and its remote write queue (`loki_ruler_wal_prometheus_remote_storage_*`), durations of the push and query routes | 115 |
| Grafana | `127.0.0.1:3000` | `grafana` | queries per data source, their errors and latency (`grafana_plugin_request_*`, `endpoint="queryData"`), the panel query path's duration, response status | 75 |
| Alloy | its own exporter | `alloy` | component health, the two write queues, dropped lines, the syslog listener | 23 (read live) |

About 310 series, 2.4 % of the 12,929 of 2026-12-12, one sample a minute each. Every component also keeps
`up` and its process's `process_resident_memory_bytes` and `process_cpu_seconds_total` (Alloy: its `alloy_resources_*`):
those are the containers' CPU and memory. Their network and disk per container have no source on this VM; cAdvisor was
not added (it needs the container runtime's socket and keeps about thirty series per container); the VM's own CPU, memory,
disk and network are the node series that were already there. A histogram keeps the routes and handlers someone waits for
(`loki_api_v1_push`, `loki_api_v1_query`, `loki_api_v1_query_range`; Grafana's `/api/ds/query`) and the buckets from 50 ms
to 10 s, enough for a p50 and a p95 (`tests/observability.py`, `platform_metrics`). Grafana's `/metrics` answers by default
(no `[metrics]` section in `grafana.ini`, nothing changed there) on the published port, LAN only.

The dashboard **Observability** (folder Infrastructure, `scripts/grafana-dashboards.py`, refresh one minute): health per
component, ingestion and growth (samples a second, active and new series, storage and growth over a day, log lines and
bytes), query latency (p50 and p95 for each of the three, slow and concurrent queries), what is dropped or refused, the
write queues, the syslog listener, and the VM's processor, memory, filesystems and network.

Ten alerts, group `observability-platform` (all `increase_prometheus` on counters; none fires on an empty database
except the one that says the platform has stopped reporting):

| Alert | Fires when | Why it is quiet at the baseline |
|---|---|---|
| `ObservabilityComponentDown` (critical) | a component's `up` is 0 for 5 minutes | all six answer |
| `ObservabilityComponentNotScraped` | fewer than six `up` series for 10 minutes (the agent stopped or lost a block) | six series |
| `ObservabilityNotIngesting` (critical) | under 1 sample a second for 10 minutes | about 215 a second (12,929 series a minute) |
| `ObservabilityLogsNotIngesting` | no log line for 30 minutes | every host's journal and the firewall write continuously |
| `ObservabilityRemoteWriteFailing` | the agent's (`prometheus_remote_storage_*`) or the ruler's (`loki_ruler_wal_prometheus_remote_storage_*`) remote write fails for 10 minutes | the receiver is on the same VM |
| `ObservabilityLogsDropped` | lines dropped by the agent or refused by Loki for 15 minutes | none dropped since #415 |
| `ObservabilityLokiRulerFailing` | a rule group fails to evaluate for 10 minutes (a result over the group's limit counts) | #416's groups evaluate |
| `ObservabilityAlertDeliveryFailing` | notifications failed in 30 minutes, for 15 | Discord's webhook answers |
| `ObservabilitySeriesJump` | active series over 1.3 times those of a day ago, for 30 minutes | a rollout changes under 10 % |
| `ObservabilityLogVolumeJump` | the hour's log rate over 4 times the same hour a day ago, above 500 B/s | wide: a scan wave is about double |

Memory and disk exhaustion of the VM are the generic rules `MemoryAvailableLow`, `MemoryAvailableCritical`,
`DiskFillingUp` and `DiskAlmostFull`, which have no instance filter. What the platform cannot say about itself: if
VictoriaMetrics or vmalert is down these rules do not run (`HostSilent` of the other hosts and the Homepage cards remain).

**Read live, 2026-12-12 (the lead, each component's `/metrics` on the VM's loopback):** every VictoriaMetrics, vmalert
and Alloy name kept here, Loki's distributor, ingester and `loki_prometheus_rule_*` names (this release's prefix is
`loki_`), its request durations with the three routes and bounds 0.005 to 100, Grafana's `grafana_build_info`,
`grafana_api_response_status_total` and the `/api/ds/query` durations, and the plugin series
`grafana_plugin_request_*`. Two names written from the documentation were wrong and are corrected: the ruler's queue is
`loki_ruler_wal_prometheus_remote_storage_*`, and Grafana has no `grafana_datasource_request_*`. `loki_discarded_*` is absent
until something is discarded, as for any counter nothing incremented.

**Still unproven until deployed:** the series count after the keep rules (the table is an estimate), the thresholds of
`ObservabilitySeriesJump` and `ObservabilityLogVolumeJump` (chosen wide, not measured), that none of the ten fires on real
data, and Grafana answering `/metrics` without sign-in through the published port. Check each panel after
`make observability-agents OBSERVABILITY_AGENTS_APPROVED=yes` and the dashboards' deployment, and compare
`count({job=~"victoria-metrics|vmalert|alertmanager|loki|grafana|alloy"})` with the table.

Seen at the first deployment (2026-12-12): Alloy's own exporter labels its targets `job="integrations/self"` with the
host as `instance`, and those win over the scrape's `job_name`; no series arrived under `job="alloy"` and the sixth
`up` was missing. The block now renames both labels to `alloy` before its keep rule.

## Not verified until read live

- The workstation's journal (TASK-120): Alloy, without a `path` and in `systemd-journal`, reads the per-user files
  too (`user-1000*`, `user-1001*`, review 120); every entry there comes from a uid from 1000 or a unit below
  `user-N.slice`, and both are dropped by relabelling. That systemd's lines carry `UNIT`, `JOB_TYPE`, `JOB_RESULT`,
  `UNIT_RESULT`, `EXIT_CODE`, `EXIT_STATUS` and `CPU_USAGE_NSEC` as documented is not verified; an unrebuilt systemd
  line is dropped, so a difference loses lines, never leaks. Nor whether Alloy, resuming from its saved cursor after a
  stop longer than its one-minute `max_age`, skips the older entries (lost, never sent unfiltered).
- The CPU pressure thresholds against the workstation's ordinary day under the budget: its root PSI was not measured.

- `etcd_server_leader_changes_seen_total` is in the etcd allow-list but was reported absent:
  `count(etcd_server_leader_changes_seen_total)` should be 3; until it is, `EtcdLeaderChangesFrequent` cannot fire.
- Whether the API answers an anonymous `/readyz` with 401 or 200 (both count), and that the observability VM reaches
  port 6443 of each server.
- That the systemd collector reads D-Bus as the agent's user (`node_systemd_unit_state{name="k3s.service"}` on the
  three servers).
- Which hosts sit under 15 % available today
  (`avg_over_time(node_memory_MemAvailable_bytes[1h]) / node_memory_MemTotal_bytes < 0.15`): each would raise
  `MemoryAvailableLow` at deployment.
- `HostOomKill`, `ContainerOomKilled`, `K3sServiceRestarted` and `PodContainerRestarted` use `increase` on counters that may already stand
  above zero when their series first appears; VictoriaMetrics' `increase` ignores a first value it judges too large,
  which should keep them from firing once at deployment. Read it after deploying.
