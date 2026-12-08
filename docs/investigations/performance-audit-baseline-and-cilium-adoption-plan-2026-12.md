---
title: Performance audit, baseline and Cilium adoption plan (2026-12-01)
description: 'Measured audit of hosts, Proxmox, network, storage, PostgreSQL, k3s and monitoring on 2026-12-01: findings by severity, the performance baseline to compare against, and the plan to replace Flannel with Cilium and Hubble.'
published: true
tags:
- investigation
- current
- audit
- performance
- baseline
- cilium
- hubble
- k3s
- proxmox
- network
- storage
- postgresql
editor: markdown
date: '2026-12-01T00:00:00.000Z'
dateCreated: '2026-12-01T00:00:00.000Z'
---

# Performance audit, baseline and Cilium adoption plan (2026-12-01)

> **ID:** INV-performance-audit-baseline-and-cilium-adoption-plan-2026-12 · **Type:** investigation · **Status:** current · **Updated:** 2026-12-01 · **Source:** Homelab/homelab-iac · commit [e55cafdf396c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/e55cafdf396cddc7448112be32285aa59bf2cea5/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12.md) · `docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12.md)
>
> **Related:** [Current handoff and next steps](/docs/handoff) · [Target homelab platform architecture](/docs/architecture/platform) · [New Proxmox cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) · [ADR-011: k3s first, Argo CD for GitOps, Headlamp for administration](/docs/decisions/adr-011-k3s-first-argocd-headlamp) · [ADR-012: External NVMe-backed Kubernetes storage, TrueNAS for backups, Ceph later](/docs/decisions/adr-012-external-nvme-storage-truenas-backups) · [ADR-015: PostgreSQL runs on three Patroni VMs outside k3s](/docs/decisions/adr-015-postgresql-runs-on-three-patroni-vms-outside-k3s)

Read-only audit of the running infrastructure with bounded benchmarks, done from `mgmt-control-01` on
2026-12-01. **Nothing was changed**: no package installed, no setting touched, no restart; every temporary
file, pod, namespace and process was removed. Raw outputs, exact command lines and the re-run scripts are on
the workstation in `.local/audit/2026-12-01/` (`hosts-network.md`, `storage-postgres.md`, `tools/`), outside Git.

Marks: **\[M\]** measured or read from the live system, **\[I\]** inferred, **\[D\]** from vendor or project
documentation.

## Verdict

The platform is healthy and far from any capacity limit: hosts average 1–3 % CPU, no memory pressure, disks
0.4–6 % busy, 10 GbE links run at line rate, PostgreSQL does about 100 transactions per second on 325 MB of
data, and the live configuration matches Git almost everywhere. Performance tuning is not what this platform
needs first. Four things are:

1. **Nothing is backed up** (databases, the NFS export, guests, etcd snapshots, TrueNAS datasets). Known and
   deferred, but it is the only finding that can lose data for good.
2. **The network port of `pve-management` loses inbound packets under load** (2–7 % at 500–900 Mbit/s). It is
   the path to the workstation, Home Assistant and one corosync member.
3. **The slowest-flushing NVMe (`pve-lab`) carries the PostgreSQL leader and an etcd member**; etcd on that
   node is above etcd's own latency guidance.
4. **The Flannel VXLAN overlay costs 12–33 % of throughput on the 10 GbE path** and the Kubernetes control
   plane has no metrics at all. Cilium with native routing and Hubble addresses both: **GO**, plan in part D.

## Applied on 2026-12-01

The operator approved everything except backups and opened a 30-minute window the same day. Sections A to F
below describe the state **before** these changes.

| Finding | Done | Observed |
| --- | --- | --- |
| M1 | PostgreSQL leader moved to `pg-01` (planned switchovers); `failover_priority` 3 / 1 / 2 for `pg-01` / `pg-02` / `pg-03` | timeline 7, both standbys streaming, lag 0, address `.60` on `pg-01` |
| L2, L3, L4, L5 | `k3s-server-01..03`, `pg-01..03`, `storage-01`: CPU model `x86-64-v3`, one virtio queue per core, `firewall=0` on the NIC; `k3s-server-01` 12 → 8 GB, `pg-03` 2 → 4 GB. One VM at a time: plan, apply, reboot | AVX2 and the queues visible in every guest; nodes Ready, members streaming, NFS export back |
| M4 | etcd metrics exposed on the three servers (`etcd-expose-metrics`); Alloy scrapes etcd, the API server, CoreDNS and Traefik with keep-lists | `:2381/metrics` answers on the three nodes |
| M5 (part) | thin-pool metadata on `pve-compute` grown online from 112 / 116 MiB to 1.1 GiB each | metadata usage 12.9 % → 1.7 % and 10.6 % → 1.5 % |
| L9 | Authentik keeps its database connections for 60 s, with health checks | – |
| L10 (part) | `track_io_timing`, `track_wal_io_timing`, `wal_compression = lz4`, `random_page_cost = 1.1`, by reload | no restart, no failover |
| L11 (part) | inotify limits raised on the k3s nodes | 8192 instances, 524288 watches |
| H1 | tried at runtime on the NIC: `disable-k1`, EEE off, link renegotiation, receive ring 4096 — **no effect** (21–37 Mbit/s inbound to the workstation before and after), all reverted | the cable or the switch port remains: a physical step |

Not done, and why: C1 and H2 (backups, not approved yet); M2 corosync (after H1 is fixed); M3, M6, L1 (hands on
the hardware, the BIOS, and a restart of the workstation this work runs from); L6 (needs a reboot of
`pve-compute`); the thin-pool and SMART series and the new alerts of M4/M5; `pg_stat_statements`; the k3s patch
release; `deploy-runner-01` and the guests built from the shared module.

### Cilium, the same day

The operator gave the word for part D in the afternoon. It was rehearsed on two throwaway VMs on `pve-lab`
(built from a copy of the k3s root, converted from Flannel with the real playbook, destroyed afterwards), then
applied to the three servers ([TASK-041](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/tasks/TASK-041-cilium-replaces-flannel-and-kube-proxy-on-the-k3s-cluster-wi.md),
[ADR-019](/docs/decisions/adr-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing)). The rehearsal
changed two things in the plan of part D, which is kept below as written:

- **One step, not two.** With kube-proxy kept, ServiceLB's host ports need the standalone `portmap` plugin in
  `/opt/cni/bin`; nothing installs it in this mode and no pod got a sandbox. Cilium replaces kube-proxy from
  the first boot (`disable-kube-proxy`, `kubeProxyReplacement: true`, `bpf.masquerade: true`).
- **Traefik's Service needs `internalTrafficPolicy: Local`.** With only the external policy `Local`, the node
  holding the shared address refused its own pods and its own API server on that address.

| | Flannel + kube-proxy (same morning, NIC queues on) | Cilium, native routing |
| --- | --- | --- |
| pod ↔ pod, 10 GbE path, one stream | 5.71 Gbit/s | 8.96 Gbit/s |
| four streams | 8.68 Gbit/s | 9.32 Gbit/s |
| reverse direction | 5.58 Gbit/s | 8.01 Gbit/s |
| through a Service | 5.59 Gbit/s | 8.98 Gbit/s |
| same node | 46.1 Gbit/s | 60.0 Gbit/s |
| ping between pods, average | 0.29 ms | 0.21 ms |
| largest unfragmented payload | 1422 bytes | 1472 bytes |

Retransmissions per 10-second run rose with the throughput (about 2 k → 20 k on one stream): the path now runs
at the line rate of the hot ConnectX card (M3). The interruption lasted 4 min 16 s from the stop of k3s to the
last pod Running; the rollback (three VM snapshots taken with k3s stopped) was rehearsed and took 39 s.

etcd is bound by the drives (M1), not by the network, and the figures say so: mean WAL fsync 2.4 and 2.3 ms on
servers 01 and 02 before and after, API-to-etcd requests 2.1 → 2.2 ms. Server 03 rose from 5.8 to 8.2 ms in the
first 15 minutes, with the restart's writes and its VM snapshot still in place (copy-on-write on the slowest
drive), and was back at 5.3 ms later the same day with the snapshot still there: the restart, not Cilium. The agents use 275 to 420 MB per node, more than the
150–300 MB estimated in part D.

## A. Infrastructure assessment

### Discovered infrastructure \[M\]

| Host | Hardware | Uplink | Runs |
| --- | --- | --- | --- |
| `pve-management` .10 | Lenovo Tiny, i5-10500T 6c/12t, 32 GB, KIOXIA BG6 256 GB | 1 GbE (I219-LM) | workstation VM 100, Home Assistant VM 390, one router container |
| `pve-core` .11 | Lenovo tower, i7-11700 8c/16t, 32 GB, Kingston NV1 1 TB | 10 GbE (ConnectX-4 Lx, DAC) | `k3s-server-02`, `pg-01`, `dns-01`, one router container, four stopped Windows VMs |
| `pve-infra` .12 | mini PC, Celeron N5095A 4c, 8 GB, SATA SSD 256 GB | 1 GbE (RTL8168) | five media containers |
| `pve-compute` .14 | Ryzen 9 9950X3D 16c/32t, 32 GB, 970 EVO 1 TB + 990 PRO 2 TB | 10 GbE (ConnectX-4 Lx, DAC) | `k3s-server-01`, `pg-03`, `storage-01` (NFS), both CI runners |
| `pve-lab` .16 | mini PC, Ryzen 7 6800H 8c/16t, 32 GB, DRAM-less NVMe 512 GB | 2.5 GbE (RTL8125) | `k3s-server-03`, `pg-02` (leader today), `dns-02` |
| TrueNAS .13 | Intel N100, 16 GB, mirror 2 × 8 TB + two single-disk pools, USB boot stick | 10 GbE | Forgejo, Nextcloud, Plex, qBittorrent; media exports |

- **Proxmox**: one cluster `doku-lab`, 5 nodes, quorate, Proxmox VE 9.3.1 on kernel 7.0.14, every package
  version identical on the five nodes (the handoff still says 9.2). No HA resources, no replication, no shared
  storage, no backup job, firewall disabled at datacenter level. Storage is one LVM-thin pool per node (plus
  `lab-vms` on `pve-compute`); ZFS is not used on the nodes.
- **Network**: one flat `192.168.0.0/24` on `vmbr0` everywhere, MTU 1500, no VLAN, no bond; QNAP
  QSW-M3216R-8S8T switch; pfSense with a 2.5 GbE LAN port. Corosync, management, migration, NFS, guests and LAN
  clients share that one network.
- **Kubernetes**: k3s v1.35.8+k3s1, three servers with embedded etcd (6/4/4 vCPU, 12/8/6 GB), Debian 13,
  kernel 6.12, containerd 2.2.7, cgroup v2. Flannel VXLAN (MTU 1450), kube-proxy in iptables mode, the k3s
  network policy controller (4 policies, all Argo CD's), Traefik as a DaemonSet behind ServiceLB, shared address
  `192.168.0.45` held by kube-vip. 53 running pods, 11 Argo CD applications, all Synced/Healthy.
- **PostgreSQL**: 18.7 under Patroni 4.0.7 on three VMs, quorum synchronous commit, etcd as DCS on the same
  VMs, address `.60` moved by vip-manager. 15 databases, 325 MB in total.
- **Storage for Kubernetes**: `nvme-shared` (NFS 4.2 from `storage-01`, `sync` export, `Retain`) holds 85 MB of
  application files; `local-path` holds only VictoriaMetrics and Loki. All application data proper is in
  PostgreSQL.
- **Monitoring**: Alloy → VictoriaMetrics (8,844 series, 90 days) and Loki (7 days), vmalert with 28 rules,
  Grafana with 9 dashboards; node metrics from 13 machines, kubelet/cAdvisor (a short keep-list),
  kube-state-metrics, PostgreSQL and Patroni, the switch over SNMP, pfSense, TrueNAS, blackbox probes.

### Already configured correctly — leave alone

- CPU governor `performance` with EPP `performance` on all hosts (intel_pstate/HWP and amd-pstate-epp), boost on
  where firmware allows it, microcode packages installed and loaded, default mitigations, IOMMU on, time in sync.
- No memory pressure, no host swapping, no OOM kill, guest steal time ≤ 0.23 %; vCPU:thread ratio ≤ 1.25.
- Virtual disks: `virtio-scsi-single`, `iothread=1`, `aio=io_uring`, `cache=none`, `discard=on`, `ssd=1`;
  guest agent on; `fstrim.timer` active in every guest, so the discard chain works end to end. Guest and host
  sync-write figures agree within 10 %: virtualisation adds no meaningful storage overhead.
- NIC offloads on hosts and guests, mlx5 queue and IRQ layout, `irqbalance` off with managed IRQs.
- MTU 1500 on a flat network with mixed 1/2.5/10 GbE devices: correct. Jumbo frames, RDMA/RoCE and SR-IOV are
  not justified (section E.6).
- NFS export: `sync`, NFSv4.2, 16 server threads, `hard,noatime` on the clients; volumes re-bind by name after a
  rebuild because the directory comes from namespace and claim name.
- PostgreSQL: no drift against the Ansible role; durability settings correct (`fsync`, `full_page_writes`,
  checksums, `synchronous_commit on`, quorum commit, `use_pg_rewind`, slots, `failsafe_mode`); memory and
  checkpoint settings fit (cache hit 99.8–100 %, 990 timed against 2 requested checkpoints, no temp files, no
  deadlocks, no statement above 1 s, autovacuum healthy). **No connection pooler is warranted** (74 of 200
  connections, 1 active).
- k3s: API server p99 ≤ 25 ms for writes and ≤ 5 ms for reads, in-cluster DNS answers in 0–3 ms, no CPU
  throttling above 1 % for any container over 7 days, no eviction, no OOM, pods spread 18/14/21 over the three
  nodes, every workload has requests. Restart counts all date from the node reboots and the PostgreSQL upgrade of
  2026-11-26/27.
- Single replicas, one LXC per media service, PostgreSQL outside k3s, TrueNAS not used for live volumes: the
  architecture is appropriate for the load. Ceph or any distributed storage would add complexity for no gain.

## B. Performance baseline

All figures \[M\], 2026-12-01, live workloads running. iperf3: 10 s per run. fio 3.39 and iperf3 were unpacked
into temporary directories, never installed.

### Network

| Path | Single stream | 4 streams | Notes |
| --- | --- | --- | --- |
| Host ↔ host, 10 GbE (`pve-core` ↔ `pve-compute`) | 9.38–9.42 Gbit/s | same | line rate, 0–268 retransmits |
| Host ↔ host, 2.5 GbE (`pve-lab`) | 2.35 Gbit/s | same | line rate |
| Host ↔ host, 1 GbE (`pve-infra`) | 0.94 Gbit/s | same | line rate |
| **Into `pve-management`**, 1 GbE | **0.03 Gbit/s** | **0.34 Gbit/s** | broken, finding H1; outbound 0.93 Gbit/s, 0 retransmits |
| VM ↔ VM across hosts, 10 GbE (k3s node ↔ k3s node, k3s → `storage-01`) | 9.13–9.32 Gbit/s | same | 14 k–106 k retransmits per run (reordering, finding I2), throughput unaffected |
| VM ↔ VM via `pve-lab`, 2.5 GbE (k3s → PostgreSQL leader) | 2.33–2.35 Gbit/s | same | line rate |
| VM ↔ VM, same host | 40–55 Gbit/s | 44–90 Gbit/s | receiver vCPU 84–96 % |
| **Pod ↔ pod, Flannel VXLAN, 10 GbE path** (`k3s-server-01` → `-02`) | **7.49 Gbit/s** | **8.17 Gbit/s** | reverse 6.24 Gbit/s; receiver 57 % CPU; **12–33 % below the VM figure** |
| Pod ↔ pod, Flannel VXLAN, 2.5 GbE path (`-03` → `-02`) | 2.27 Gbit/s | 2.27 Gbit/s | reverse 2.07; 3 % below the VM figure |
| Pod → ClusterIP Service, across nodes | 2.27 Gbit/s | – | same as direct: kube-proxy adds nothing measurable at this rate |
| Pod ↔ pod, same node | 46.6 Gbit/s | – | |

[//]: # (end of table)

| Latency (ICMP, 200–500 packets at 10 ms) | min / avg / max / mdev (ms) | Loss |
| --- | --- | --- |
| Host ↔ host and VM ↔ VM, all 16 paths | avg 0.11–0.39, max 1.9 | 0 % |
| Pod → pod across nodes (10 GbE path) | 0.12 / 0.35 / 0.95 / 0.12 | 0 % |
| Pod → pod across nodes (2.5 GbE path) | 0.13 / 0.45 / 1.40 / 0.18 | 0 % |
| Pod → pod, same node | 0.01 / 0.04 / 0.12 / 0.03 | 0 % |
| Pod → PostgreSQL address `.60` | 0.08 / 0.21 / 0.53 / 0.08 | 0 % |
| Pod → `storage-01` | 0.14 / 0.26 / 0.81 / 0.10 | 0 % |

Other: pod path MTU 1450 (1422-byte payload passes with DF, 1423 does not). In-cluster DNS (10 queries each):
cluster names 0–3 ms, a published name 0 ms, an uncached external name 27 ms once then 0. `ndots:5`, one CoreDNS
replica, cache 30 s.

Reproduce (pods of image `nicolaka/netshoot:v0.14` pinned with `nodeName` in a temporary namespace; server
`iperf3 -s`):

```
iperf3 -c <server> -t 10 -J            # single stream; add -P 4, or -R for the reverse direction
ping -c 200 -i 0.01 -q <target>        # latency
ping -c 2 -M do -s 1422 <pod-ip>       # path MTU (1472 expected once the overlay is gone)
for i in $(seq 10); do dig +noall +stats <name> | awk '/Query time/{print $4}'; done
```

### Storage

Sync-write latency, the figure that matters for etcd and WAL (`fio --rw=write --bs=8k --ioengine=sync
--fdatasync=1 --size=64m --overwrite=1 --runtime=30`, temporary file):

| Where (drive) | ops/s | p50 | p99 | p99.9 | Carries |
| --- | --- | --- | --- | --- | --- |
| `pve-management` host (KIOXIA BG6) | 5,054 | 0.18 ms | 0.24 ms | 0.8 ms | workstation, Home Assistant |
| `pve-infra` host (SATA) | 3,206 | 0.29 ms | 0.43 ms | 1.0 ms | media containers |
| `k3s-server-02` / `pg-01` (Kingston NV1) | 1,564 / 1,540 | 0.59 ms | 1.1 ms | 1.6–2.0 ms | etcd member, PostgreSQL standby |
| `k3s-server-01` / `pg-03` (970 EVO) | 896 / 918 | 1.04 ms | 3.9 ms | 4.1 ms | etcd leader, PostgreSQL standby |
| `storage-01` export (990 PRO) | 624 | 0.99 ms | 12.9 ms | 23.7 ms | NFS volumes |
| **`k3s-server-03` / `pg-02` (`pve-lab` NVMe)** | **225 / 227** | **4.4 ms** | 8.4 / 5.1 ms | 9.1 / 15.7 ms | etcd member, **PostgreSQL leader** |
| NFS volume from a k3s node | 130–149 | 5.6–5.7 ms | 27–43 ms | 28–64 ms | `nvme-shared` |

No drive has power-loss protection; these are honest consumer-NVMe flush figures, not a configuration fault.

| Where | Seq write / read 1M (MB/s) | 4k randread QD1 / QD32 (IOPS) | 4k randwrite QD1 / QD32 (IOPS) |
| --- | --- | --- | --- |
| `pve-management` (KIOXIA BG6) | 2,841 / 3,453 | 14.7 k / 141 k | 38.7 k / 122 k |
| `pve-core` (Kingston NV1) | **209** sustained (856 first pass) / 2,114 | 16.0 k / 136 k | 73.7 k / 51 k (p99.9 72 ms) |
| `pve-infra` (SATA) | 469 / 545 | 9.2 k / 45.7 k | 22.7 k / 64 k |
| `pve-compute` (970 EVO) | 2,474 / 3,555 | 17.4 k / 396 k | 66.9 k / 304 k |
| `pve-lab` NVMe | 822 / 2,156 | 12.7 k / 82 k | 56.5 k / 137 k |
| `storage-01` local (990 PRO, thin) | 2,491 / 7,405 | 13.6 k / 74.9 k | 25.6 k / 55 k |
| NFS from another host over 10 GbE | 530–609 / 1,124 | 7.6 k / 33.6 k | **150** / 803 (every write is synchronous) |

Reproduce: `tools/bench.sh <dir> <size> <runtime> <fio-root>` on the workstation; common options `--direct=1
--ioengine=libaio`, `--bs=1M --iodepth=8` sequential, `--bs=4k --iodepth=1|32 --time_based` random, sizes
512 MB–1 GB, 10–15 s.

### Control plane and database

| Measure | Value | Guidance |
| --- | --- | --- |
| etcd WAL fsync, average since start (`127.0.0.1:2381/metrics`) | 2.6 / 2.4 / **5.7 ms** on servers 01 / 02 / 03 | p99 < 10 ms |
| etcd WAL fsync p99 bucket | ≤ 32 / ≤ 8 / ≤ 32 ms | |
| etcd backend commit p50 bucket | ≤ 4 / ≤ 4 / **≤ 16 ms** | p99 < 25 ms |
| etcd slow applies in 3.5 days | 184 / 115 / **1,432** | 0 heartbeat failures, 1–3 leader changes (reboots) |
| etcd database size | 40 MB | |
| API server request latency (non-watch) | reads p99 ≤ 5 ms, writes p99 ≤ 25 ms, p99.9 ≤ 100 ms | |
| `kubectl get --raw /readyz` from the workstation | 60–270 ms | includes TLS and the lossy port of H1 |
| PostgreSQL | 103 transactions/s, 661 MB WAL/day, replay gap 0, flush lag 5–16 ms, cache hit ≥ 99.8 % | |
| PostgreSQL connections | 74 of 200, 1 active; Authentik opens 0.83 new sessions/s | |
| Hosts, 7 days | CPU avg 1.4–3.3 %, iowait ≤ 0.8 %, disks 0.4–6 % busy | |

## C. Prioritized findings

### Critical

**C1 — No backup exists for anything.**

- *Component*: PostgreSQL (which holds the secret store and the password vault), the NFS export, every guest,
  k3s etcd snapshots, TrueNAS datasets.
- *Evidence* \[M\]: no WAL archiving, dump, cron job or backup tool on the PostgreSQL VMs; `/etc/pve/jobs.cfg`
  empty and no backup storage defined; etcd snapshots (every 12 h, 5 kept) only on each node's own disk; TrueNAS
  has no snapshot, replication, cloud-sync or rsync task. Replication protects against a dead disk, not against
  a bad statement, a bad upgrade or a compromised application.
- *Recommendation*: the smallest step that removes the unrecoverable case, with what exists today: a nightly
  per-database `pg_dump` taken from a standby, plus a copy of the latest etcd snapshot and of the NFS export
  (85 MB), written to a new dataset on the TrueNAS mirror (1.44 TiB free) with a periodic-snapshot task on that
  dataset. Proxmox Backup Server and off-site copies stay in M012.
- *Benefit*: a 24-hour recovery point for every database and for cluster state instead of none.
- *Risk*: low (reads on a standby). *Complexity*: low — one Ansible role with a systemd timer, one dataset and
  one snapshot task. *Downtime*: none.
- *Verify*: restore one dump into a scratch database and compare row counts; alert when the newest dump is
  older than 36 h.

### High

**H1 — Inbound packet loss on the `pve-management` network port.**

- *Component*: switch port 5 → cable → Intel I219-LM (e1000e) of `pve-management`.
- *Evidence* \[M\]: TCP into the host 0.03 Gbit/s (1,798 retransmits), 0.34 Gbit/s with four streams; out of the
  host 0.93 Gbit/s with none. UDP into the host: 7.2 % loss at 500 Mbit/s, 2.5 % at 900, 0.01 % at 100; reverse
  0.00 %. The switch counted 438,248 packets sent to the port, the NIC received 407,135: the gap of 31,113
  matches the 31,244 lost datagrams and every NIC error counter stayed at 0, so frames vanish between the
  switch's transmitter and the NIC's MAC. Every steady-state corosync "link down" since 2026-11-27 involves this
  node (3, 11 and 4 events on three days), plus three "token not received" warnings.
- *Impact*: the workstation (all deployments, this session), Home Assistant and a Tailscale router receive
  through this port; large downloads to the workstation crawl; corosync flaps.
- *Recommendation*, in order, re-testing after each: replace the cable; move to another switch port; then at
  runtime `ethtool --set-priv-flags <nic> disable-k1 on` and EEE off (a known remedy class for I219 links
  \[I\]); then firmware settings. Root cause not determined: the audit was read-only.
- *Benefit*: a usable 1 GbE into the management host and a quiet corosync. *Risk*: low. *Complexity*: low
  (physical). *Downtime*: seconds of link loss per attempt; the cluster keeps quorum with four nodes.
- *Verify*: `iperf3 -c 192.168.0.10 -t 10` ≥ 0.9 Gbit/s with near-zero retransmits; `iperf3 -u -b 900M` loss
  < 0.1 %; no corosync link event for a week.

**H2 — TrueNAS: no snapshots, application databases on single disks, mirror 80.7 % full.**

- *Evidence* \[M\]: no snapshot or replication task; Forgejo's and Nextcloud's own PostgreSQL live on
  `apps-pool`, one SATA SSD; `fastpool` is one USB SSD; `tank` (mirror 2 × 8 TB) has 1.44 TiB free; `pve-pool`
  is offline with a stale share and a permanent critical alert; boot device is the known USB stick (79 % busy).
- *Recommendation*: periodic-snapshot tasks on the Forgejo, Nextcloud and application datasets now (free,
  instant); replicate `apps-pool` application data to `tank`; remove the stale pool entry; boot SSD when the
  hardware arrives. Pool and dataset changes need the operator's word each.
- *Benefit*: Git history and files survive an operator mistake or one SSD dying. *Risk*: low. *Complexity*:
  low. *Downtime*: none.
- *Verify*: snapshots listed and a file restored from one; replication task green.

### Medium

**M1 — The slowest-flushing drive carries the PostgreSQL leader and an etcd member.**

- *Evidence* \[M\]: `pve-lab`'s DRAM-less NVMe flushes in 4.4 ms (p50) against 0.6 ms on `pve-core` and 1.0 ms on
  `pve-compute`. On `k3s-server-03` the etcd WAL fsync averages 5.7 ms, the backend-commit median sits in the
  8–16 ms bucket and 1,432 slow applies were logged in 3.5 days (184 and 115 on the others). `pg-02` on that
  drive is the PostgreSQL leader and the DCS leader. That host also has the highest steady I/O pressure
  (0.9 %) and 12 % wear after 6,180 hours.
- *Recommendation*: (a) a planned Patroni switchover to `pg-01`, and give `pg-01` a higher
  `failover_priority` so the leader prefers the faster drives — cuts a commit from about 5 ms to about 1.5 ms
  \[I\]; (b) keep etcd as is for now, it is stable; (c) when hardware is next bought, a drive with power-loss
  protection for `pve-lab` fixes both at the root.
- *Risk*: a switchover interrupts connections for a few seconds; needs approval. *Complexity*: low.
  *Downtime*: seconds. *Verify*: `patronictl list`; flush lag in `pg_stat_replication`; fsync histogram once
  etcd is scraped (M4).

**M2 — Corosync: one link on the shared LAN, a shortened token, constant retransmits on `pve-core`.**

- *Evidence* \[M\]: a single knet link on `vmbr0`; `token_coefficient: 125` (default 650) gives a 3,375 ms token
  instead of 4,950 ms and is recorded nowhere in the repository; `pve-core` logs about 1,100 "Retransmit List"
  lines per hour since 2026-11-24 with no drop counter moving (cause not determined).
- *Recommendation*: fix H1 first and re-count. Then restore the default coefficient unless there was a reason
  for 125, and record the value in the repository. A second corosync link is worth adding only when a second
  NIC per host is cabled; with no HA resources there is no fencing risk today.
- *Risk*: editing `corosync.conf` is a cluster-wide change (approval; done one version bump at a time).
  *Complexity*: low. *Downtime*: none. *Verify*: `corosync-cfgtool -s`, zero retransmit lines per hour.

**M3 — `pve-compute`: 10 GbE adapter at a constant 85 °C, fan-control unit failing at every boot.**

- *Evidence* \[M\]: ConnectX-4 Lx at 85 °C for 3.4 days regardless of traffic (driver high-water mark 89 °C,
  critical 105 °C); case fans at 650–720 rpm; the host's `pve-quiet-fans.service` exits with "Unsafe initial
  conditions" at each of the last three boots; the same card in `pve-core` runs at 74 °C. The 740 input errors
  on that switch port all date from 2026-11-25.
- *Recommendation*: direct airflow over the card (a slot fan or a different slot) and one owner for fan
  control: fix or remove the unit, and put it in Ansible. The existing alert `ProxmoxNetworkAdapterHot` covers
  the symptom.
- *Risk*: none. *Complexity*: low (physical). *Downtime*: a host shutdown if the card moves — park the guests
  on `pve-lab` first. *Verify*: card < 70 °C in Grafana.

**M4 — The Kubernetes control plane, the ingress and DNS are not monitored.**

- *Evidence* \[M\]: no series for etcd, the API server, CoreDNS, Traefik, kubelet health or the scheduler; no
  SMART/NVMe wear series; no LVM thin-pool series; PostgreSQL WAL and checkpoint-timing series are dropped by
  the relabel rule; `track_io_timing` off; `pg_stat_statements` preloaded but never created. The fsync problem
  of M1 was only visible by querying etcd by hand. Details and proposals in section E.7.
- *Recommendation*: scrape what already exists with Alloy (no new exporter for the control plane): etcd on
  each server (`etcd-expose-metrics`), the API server, CoreDNS `:9153`, Traefik's metrics port; add alerts for
  etcd fsync p99, leader changes, API errors and thin-pool usage. Do this **before** the CNI change so the
  migration has a before/after.
- *Risk*: low; about 1–2 k more series on 8.8 k. *Complexity*: low (Alloy config, vmalert rules, one k3s
  flag). *Downtime*: a k3s restart per server for the etcd flag. *Verify*: the series exist; dashboards filled.

**M5 — `pve-core` thin pool is overcommitted and nothing watches thin pools.**

- *Evidence* \[M\]: 932 GB provisioned on an 849 GB pool, 54 % used, mostly four stopped Windows VMs; no
  autoextend; no metric or alert sees pool data or metadata usage. A full pool suspends `k3s-server-02`, `pg-01`
  and `dns-01` at once. On `pve-compute` the pool metadata volumes are only 112 and 116 MiB (10–13 % used).
- *Recommendation*: alert on pool data and metadata above 80 % (textfile collector fed by `lvs`, through the
  existing Alloy on the hosts); grow the metadata volumes on `pve-compute` online (`lvextend
  --poolmetadatasize +1G`); decide where the stopped Windows VMs live.
- *Risk*: low. *Complexity*: low. *Downtime*: none. *Verify*: `lvs -o+metadata_percent`; alert fires in a test.

**M6 — Turbo Boost is disabled in firmware on `pve-management`.**

- *Evidence* \[M\]: MSR 0x1a0 bit 38 set, `no_turbo=1`, all threads capped at 2.3 GHz; rated turbo 3.8 GHz \[D\];
  package peaks at 54 °C. The workstation VM on it is the only OpenTofu and Ansible executor.
- *Recommendation*: enable turbo in the BIOS at the next reboot of that host. Up to 65 % more single-thread
  speed for plans, playbooks and the desktop \[I\]. *Risk*: more heat in a Tiny chassis — watch the temperature.
  *Complexity*: low. *Downtime*: one host reboot (workstation and Home Assistant down for minutes).
  *Verify*: `cpupower frequency-info`, `no_turbo=0`.

**M7 — The pod network gives up 12–33 % of the 10 GbE path to VXLAN.**

- *Evidence* \[M\]: section B: 7.5 / 8.2 / 6.2 Gbit/s pod to pod against 9.1–9.3 Gbit/s VM to VM on the same
  wire, with the receiving node at 57 % CPU; on the 2.5 GbE path the link is the limit and the overlay costs 3 %.
- *Impact*: none on today's traffic (the busiest port averages 5 Mbit/s). It matters as the ceiling for the
  future (25 GbE, storage traffic from pods) and as the measured reason for the routing choice in part D.
- *Recommendation*: Cilium with native routing (part D). *Verify*: the same iperf3 runs after migration,
  expected ≥ 9 Gbit/s on the 10 GbE path \[I\] and path MTU 1500.

### Low

| # | Component | Current state and evidence \[M\] | Recommendation | Benefit | Risk · complexity · downtime | Verify |
| --- | --- | --- | --- | --- | --- | --- |
| L1 | Workstation VM 100 | 10 GB RAM, 2.1 GB in swap, 685 k pages swapped out in 3 days; its host has 14.6 GB free; disk `iothread=0` | 16 GB and `iothread=1` at the reboot of M6 (state lives on the workstation: plan must show only those two changes) | no swapping during plans and browser use | low · low · VM restart | `vmstat`, `free` |
| L2 | `pve-compute` RAM | 26 of 30 GB committed (87 %), KSM already running; `k3s-server-01` has 12 GB and peaks at 5.9 GB; `deploy-runner-01` 4 GB, peaks 0.5 GB; `pg-03` 2 GB while its peers have 4 GB | `k3s-server-01` → 8 GB, `deploy-runner-01` → 2 GB, `pg-03` → 4 GB (equal members: any can lead) | 6 GB of headroom, symmetric PostgreSQL | low · low · one restart per VM | host `MemAvailable` |
| L3 | Guest CPU model | every Linux VM is `x86-64-v2-AES`: no AVX/AVX2/BMI/PCID in guests; four of five hosts are x86-64-v3, `pve-infra` (no AVX) runs only containers | `x86-64-v3` for the k3s and PostgreSQL VMs through the module default; keep v2 where a guest may land on `pve-infra` | faster crypto, compression and checksums in Go and PostgreSQL; not measured, guest CPU averages 1–9 % | low (cold moves between the four hosts still work) · low · VM restart | `/proc/cpuinfo` flags |
| L4 | virtio NIC queues | single queue on 4–12 vCPU guests; not a limit today (9.2 Gbit/s, busiest vCPU 29–56 %) | `queues = vCPUs` on the k3s servers and `storage-01`, **before** the Cilium baseline so both runs use the same layout | spreads receive work; headroom for eBPF | low · low · VM restart | `ethtool -l eth0` |
| L5 | Guest NIC `firewall=1` | the Proxmox firewall is disabled cluster-wide, yet every guest gets a firewall bridge and veth pair that filter nothing | choose: turn the firewall on with rules (a network decision), or set `firewall = false` in the modules | one hop less per packet, or actual filtering | low · low · NIC re-plug per guest | `bridge link` |
| L6 | NVMe power saving | APST on everywhere; on the idle 990 PRO behind `storage-01` a sync write takes 19.8 ms after a 150–500 ms pause against 0.95 ms back to back | `nvme_core.default_ps_max_latency_us=0` on `pve-compute` (kernel parameter, through Ansible); power draw is not a concern here | NFS sync-write p50 from about 20 ms to about 1 ms for sparse writers \[I\] | low · low · host reboot | fio idle-gap test in `tools/bench-idle.sh` |
| L7 | Kingston NV1 on `pve-core` | sustained sequential write collapses to 209 MB/s; 4k random write p99.9 72 ms; 28 % wear after 47 TB | nothing now; do not place write-heavy guests there; first candidate for replacement | – | – | wear series once SMART is scraped |
| L8 | Metrics and logs on a node disk | VictoriaMetrics and Loki on `local-path` on `k3s-server-01`, beside the etcd leader's WAL; lost with the VM | acceptable today (245 MB); move to `nvme-shared` only if history must survive a node rebuild | – | – | – |
| L9 | Authentik connection churn | 248,921 PostgreSQL sessions in 3.5 days, each a 7–14 ms TLS handshake | persistent connections (`AUTHENTIK_POSTGRESQL__CONN_MAX_AGE`) | fewer handshakes, lower login latency | low · low · pod restart | `pg_stat_database.sessions` rate |
| L10 | PostgreSQL visibility | `track_io_timing`, `track_wal_io_timing` off; `pg_stat_statements` not created; `wal_compression` off; `random_page_cost` 4 on NVMe | turn the two trackers on, create the extension in `postgres`, `wal_compression = lz4`, `random_page_cost = 1.1`, through the role | I/O and statement visibility; smaller WAL | low · low · reload only | `pg_stat_io`, `pg_stat_statements` |
| L11 | k3s nodes | `fs.inotify.max_user_instances = 128` (Cilium's own guide warns about it); Traefik and ServiceLB pods have no requests (BestEffort); etcd snapshots never leave the node; k3s is two patch releases behind (v1.35.10+k3s1) | raise the inotify limits in the role; give Traefik requests; copy snapshots out (C1); patch upgrade before the CNI change | fewer surprises during the migration | low · low · rolling restart | `sysctl`, `kubectl get pod -o yaml` |
| L12 | Documentation drift | handoff says Proxmox VE 9.2 and workstation RAM as built; live is 9.3.1; the corosync coefficient and the fan unit exist only on the hosts | correct the handoff; bring the two host settings into Ansible or record them | repository matches reality | none | `make wiki-check` |

### Informational

- **I1 — PCIe links below capability, without effect**: `pve-core`'s ConnectX in an x4-wired slot (31 Gbit/s raw
  for a 10 Gbit/s link), `pve-management`'s Gen4 NVMe on a Gen3 platform. No AER, MCE or SMART error anywhere.
- **I2 — TCP reordering between VMs on the 10 GbE path**: 14 k–106 k retransmits per 10 s run, none of them
  loss (no drop counter moves), throughput unaffected; probably transmit-queue selection on mlx5 combined with
  vhost thread migration \[I\]. Expect the same numbers in every later pod test and do not blame the CNI.
- **I3 — Leftovers**: PostgreSQL 17 directory and packages on each member (1.4 GB), a 5.3 GB dump filling
  `pve-compute`'s root to 68 %, three pending package upgrades on every node, containers never trim, the
  stopped Windows VMs carry a CPU affinity that names CPUs `pve-core` does not have.
- **I4 — Idle resources**: nothing in k3s or on the hosts consumes resources abnormally; the largest steady
  consumers are the three k3s servers (20–25 % of one core each). No duplicate function, no sidecar worth
  removing, no polling worth slowing down.

## D. Cilium adoption plan

### Recommendation: GO

No blocker was found. Cilium **1.20.5** (current stable, released 2026-11-17) replaces Flannel, the k3s network
policy controller and, in a second step, kube-proxy. Traefik, ServiceLB and kube-vip stay.

### Compatibility \[M/D\]

| Requirement | Found | Result |
| --- | --- | --- |
| Kubernetes version | k3s v1.35.8; Cilium 1.20 is tested against 1.33–1.36 | ok |
| Kernel | 6.12 on all nodes; Cilium needs ≥ 5.10; netkit needs ≥ 6.8, IPv4 BIG TCP ≥ 6.3 | ok, with room for the optional features |
| eBPF kernel options | `BPF`, `BPF_SYSCALL`, `BPF_JIT`, `CGROUP_BPF`, `NET_CLS_ACT`, `FIB_RULES`, `NETKIT`, BTF built in; `NET_CLS_BPF`, `NET_SCH_INGRESS`, `VXLAN`, `GENEVE`, `XT_SOCKET`, `XT_TPROXY`, `WIREGUARD` as modules | ok |
| cgroup, BPF filesystem | cgroup v2, bpffs mounted | ok |
| Host firewall, `rp_filter` | none active; `all=0`, `eth0=2` (loose) | ok |
| Pod and service CIDRs | `10.42.0.0/16` (one /24 per node), `10.43.0.0/16`; no overlap with the LAN | keep both |
| Node topology | three nodes on one L2 segment, no router between them | native routing possible without touching pfSense |
| API endpoint for the agent | k3s' local load balancer listens on `127.0.0.1:6444` on every server | `k8sServiceHost` without depending on the shared address |
| Ingress and load balancing | Traefik DaemonSet, `externalTrafficPolicy: Local`, shared address as an `externalIP`, ServiceLB host ports | supported by the eBPF service implementation \[D\]; to prove in the rehearsal |
| Existing policies | 4 `NetworkPolicy` objects (Argo CD chart) | enforced natively by Cilium |
| External dependencies | PostgreSQL `.60`, NFS `.50`: reached from pods through masquerading to the node address, as today | unchanged; PostgreSQL's `pg_hba` already expects node addresses |
| Resources | agent ≈ 150–300 MB per node \[D\]; nodes have 1.7–5.7 GB available at their 7-day minimum | ok; `k3s-server-03` (6 GB) is the tightest |
| `inotify` limits | 128 instances | raise in the role (L11) |
| Conflicts | none: no service mesh, no MetalLB, no other policy engine | – |

### Architecture decisions

| Topic | Decision | Why |
| --- | --- | --- |
| Routing | **Native routing** with `autoDirectNodeRoutes` | All nodes share one L2 segment, so each node just gets a route to the others' pod /24: no encapsulation, MTU 1500, plain `ip route` to debug. The overlay measurably costs 12–33 % on the 10 GbE path and the gap grows with link speed. The one constraint — every node on the same segment — holds today and for the planned hardware; if a node ever sits behind a router, `routingMode: tunnel` is a one-value change back |
| IPAM | `cluster-pool`, `10.42.0.0/16`, /24 per node | Cilium's default and its documented mode for k3s; keeps today's ranges |
| kube-proxy replacement | **Yes, as step 2** a few days after the CNI change | Compatible with k3s (`disable-kube-proxy`); removes about 800 lines of iptables rules per node and the conntrack hop, keeps client addresses with `externalTrafficPolicy: Local`, and is what socket-level load balancing and eBPF masquerading build on. Separate step so each change is measured and rolled back alone |
| Socket-level load balancing | on (comes with the replacement) | no per-packet NAT for pod → Service traffic; no mesh sidecar that would need `hostNamespaceOnly` |
| Masquerading | eBPF, once kube-proxy is replaced | iptables-based until then |
| MTU | automatic (1500 with native routing) | nothing to set |
| Encryption | off | one trusted segment; WireGuard is a values change later and costs throughput |
| Bandwidth manager, BIG TCP | off | no workload competes for bandwidth; BIG TCP pays off at 25 GbE and above |
| Datapath mode | `veth` (default) | netkit is supported by this kernel; evaluate it later as its own measured step |
| Envoy / L7 | chart defaults, no L7 policy at first | HTTP latency and errors already exist in Traefik (to be scraped, M4); L7 visibility per namespace only where a question needs it |
| DNS visibility | yes, through one cluster-wide policy that only observes | needed for Hubble's DNS metrics; added after the datapath is validated |
| Operator | 1 replica | project convention |
| Ingress, LoadBalancer, shared address | keep Traefik, ServiceLB, kube-vip | all three work; replacing them is not required by the migration |

### Proposed Helm values (final state)

```yaml
# Cilium 1.20.5 for k3s-server-01..03. Rendered by ansible/roles/k3s into a k3s HelmChart manifest.
cluster:
  name: doku-lab
k8sServiceHost: 127.0.0.1
k8sServicePort: 6444            # k3s' local API load balancer, on every node
kubeProxyReplacement: true      # step 2; false during step 1
routingMode: native
autoDirectNodeRoutes: true
ipv4NativeRoutingCIDR: 10.42.0.0/16
enableIPv4Masquerade: true
bpf:
  masquerade: true              # step 2; unset during step 1
ipam:
  mode: cluster-pool
  operator:
    clusterPoolIPv4PodCIDRList: ["10.42.0.0/16"]
    clusterPoolIPv4MaskSize: 24
operator:
  replicas: 1
  prometheus:
    enabled: true
prometheus:
  enabled: true
resources:
  requests: {cpu: 100m, memory: 256Mi}
rollOutCiliumPods: true
hubble:
  enabled: true
  relay:
    enabled: true
  ui:
    enabled: true
  tls:
    auto:
      method: cronJob           # certificates renew by themselves, no cert-manager dependency
  metrics:
    enabled:
      - dns
      - drop
      - tcp
      - flow
      - port-distribution
      - icmp
```

Hubble metric labels stay at the default context first; add `labelsContext=source_namespace,source_workload,
destination_namespace,destination_workload,traffic_direction` per metric once the series count has been
measured. No `httpV2` at first.

### Required k3s configuration (`/etc/rancher/k3s/config.yaml`, from the role)

```yaml
flannel-backend: "none"
disable-network-policy: true
disable-kube-proxy: true        # step 2 only
etcd-expose-metrics: true       # M4, independent of Cilium
```

`cluster-cidr` and `service-cidr` stay. With Flannel off, k3s uses the standard CNI directories, which are
Cilium's defaults \[D\]; to confirm in the rehearsal.

### Migration strategy

| | In place, one window | In place, node by node (Cilium's dual-overlay guide) | Rebuild the Kubernetes layer |
| --- | --- | --- | --- |
| How | stop k3s on the three servers, snapshot the VMs, switch the configuration, reboot | install Cilium beside Flannel with a second pod range and tunnel port, drain and convert each node, then remove Flannel | destroy and recreate the three VMs, bootstrap, redeploy everything |
| Downtime | one interruption of 10–15 minutes for everything behind the ingress | none in theory; in practice each single-replica service goes down when its node drains | 1–2 hours |
| Complexity | low: one configuration change | high: per-node configuration objects, policies off during the move, a new pod range for good, leftover settings | high: many Make targets in the right order |
| Risk | low with a rehearsal; the VM snapshots restore the exact previous state | medium: longest mixed state, untested with an existing policy provider | **high**: see below |
| Rollback | roll back three VM snapshots, start k3s | per node, by hand | none once the old VMs are gone |
| End state | identical to a fresh install by the same role | pod range differs from `cluster-cidr`; migration settings remain | identical |

**Recommended: in place, one window.** The rebuild is not cleaner here, because the role is already
declarative — a rebuilt node and a converted node end up with the same files — and it is riskier, because not
all state is outside the cluster \[M\]:

- **The secret store itself runs in k3s** (Phase, database on the shared PostgreSQL). Every `*-deploy` target
  reads its secrets from it, so a rebuild needs the age recovery bundle first.
- Kubernetes Secrets are written by Make targets from the store, not by Argo CD: about 30 objects across 13
  namespaces would have to be re-created in dependency order, Argo CD and the CSI driver first.
- Metrics and log history (VictoriaMetrics, Loki on `local-path`), Alertmanager silences and the Redis/Valkey
  caches are lost; certificates are re-issued by cert-manager (rate limits apply to repeated attempts).
- What survives a rebuild without help: every application database, the four `nvme-shared` volumes (they
  re-bind by name), the DNS answers and the shared address (both in Git).

The node-by-node method buys continuity that single-replica services cannot use, at the price of a pod range
that no longer matches the k3s configuration.

### Procedure

Preparation (no window):

1. Land M4 (control-plane metrics), L4 (NIC queues), L11 (inotify, k3s patch release) and re-run section B, so
   the baseline differs from the post-migration run by the CNI only.
2. Implement the repository changes below with `k3s_cni: flannel` still the default; `make k3s-cluster-check`
   proves the rendered files.
3. **Rehearse** on two throwaway VMs built with the same role and `k3s_cni: cilium`: bootstrap from nothing,
   Traefik with the shared-address pattern and `externalTrafficPolicy: Local`, a ServiceLB port, an NFS volume,
   a connection to PostgreSQL, `cilium connectivity test`, then the kube-proxy step, then a node reboot. Destroy
   the VMs.

Step 1 — CNI (window, 30 minutes reserved):

1. Resolve the secrets before anything stops: run the whole play inside one
   `scripts/secrets.py run /k3s -- make k3s-cluster-configure …` (Phase goes down with the cluster).
2. `k3s etcd-snapshot save`, copy the snapshot to the workstation.
3. Stop k3s on the three servers (`k3s-killall.sh`), then a Proxmox snapshot of VMs 310–312 — consistent because
   etcd is stopped everywhere.
4. Apply the role with `k3s_cni: cilium` (configuration file and the Cilium manifest), reboot the three VMs
   (clears `flannel.1`, `cni0` and the old rules).
5. k3s starts, its Helm controller installs Cilium on the host network (`bootstrap: true`), nodes become Ready,
   pods come back with addresses from Cilium.
6. Validate (list below). Delete the VM snapshots the same day.

Step 2 — kube-proxy replacement (a few days later, node by node, no full interruption):

1. Set `k3s_cilium_kube_proxy_replacement: true`; the role writes `disable-kube-proxy` and the two values.
2. Per server: drain, restart k3s, reboot (removes kube-proxy's rules), uncordon, check; the shared address and
   Traefik move to another server meanwhile.

**Expected downtime**: step 1, 10–15 minutes for every published name (the ingress also fronts Forgejo,
Nextcloud and Home Assistant), Authentik, Phase and Vaultwarden; PostgreSQL, DNS, media playback on the LAN and
direct addresses are not affected. Step 2: seconds per node.

**Rollback**: step 1 — stop k3s, roll back the three snapshots, start: the cluster is exactly as before, in
about 5 minutes. After the snapshots are deleted: role back to `k3s_cni: flannel`, remove the Cilium manifest and
`/etc/cni/net.d/05-cilium.conflist`, reboot. Step 2 — unset the variable, restart k3s per node.

### Post-migration validation

- `cilium status --wait` and `cilium connectivity test` (temporary namespace, removed afterwards).
- Nodes Ready, all pods Running, 11 Argo CD applications Synced/Healthy, Argo CD's own policies still enforced.
- Every probe of the "Service health" dashboard green; a LAN-only name refuses a non-LAN client (client address
  preserved); the shared address answers from each server in turn (`kube-vip` takeover).
- A pod reaches PostgreSQL at `.60` and writes to an `nvme-shared` volume.
- Section B re-run: pod ↔ pod on the 10 GbE path ≥ 9 Gbit/s expected \[I\], path MTU 1472 bytes of payload, DNS
  and latency no worse; etcd fsync and API latency unchanged.
- Hubble shows flows between namespaces, to PostgreSQL and DNS; the drop metric is flat.

### Hubble and monitoring integration

- **Hubble UI**: no login of its own, so it is published as `hubble.doku-lab.net` through Traefik with the
  `admin-lan` middleware and Authentik forward auth (`AUTHENTIK_FORWARD_AUTH`), LAN only, never through the
  tunnel. Relay stays a ClusterIP.
- **Retention**: flows live in each agent's in-memory ring buffer (4,095 by default); nothing is persisted and
  no flow export is enabled. History is the metrics, in VictoriaMetrics for 90 days like everything else.
- **Metrics**: Alloy scrapes the agents (`:9962`), the operator (`:9963`) and Hubble (`:9965`) through the
  existing pod discovery, with a keep-list as for cAdvisor: endpoint and policy state, drops by reason, DNS
  queries and errors, TCP flags, flows by verdict, BPF map pressure, agent errors. Estimate 1–3 k series on
  8.8 k; measure after a day and trim.
- **Dashboards**: the upstream Cilium agent, operator and Hubble (DNS, network) dashboards as JSON in
  `services/observability/dashboards/`, restyled like the others.
- **Alerts**: agent not ready on a node, unreachable nodes, sustained policy drops, DNS error ratio, BPF map
  above 90 %.
- **Policies**: Kubernetes `NetworkPolicy` keeps working. First Cilium-specific object: one
  `CiliumClusterwideNetworkPolicy` that makes DNS visible without denying anything (`enableDefaultDeny` off).
  Real restrictions (who may reach PostgreSQL, the secret store) come afterwards, namespace by namespace, using
  what Hubble shows.

### Infrastructure as Code integration

Ownership, to avoid a circular bootstrap: **the CNI belongs to the k3s role**, as a `HelmChart` manifest in
`/var/lib/rancher/k3s/server/manifests/` next to `kube-vip.yaml` and `traefik-config.yaml`, with
`bootstrap: true` so k3s' own Helm controller installs it on the host network before any pod network exists
(field confirmed on the live cluster). **Argo CD owns only what needs a working network**: the Hubble UI route,
policies, dashboards. Argo CD never manages the Cilium chart, so it cannot cut the branch it sits on. Upgrades:
change the pinned version in the role, run `make k3s-cluster-configure`; one minor version at a time, pre-flight
check as documented upstream. Disaster recovery: a rebuilt node gets the CNI from the same role, with no extra
step; the only outside dependencies are the chart repository and the image registry (pin the chart digest;
embedding the chart in the manifest is possible if an offline bootstrap is ever wanted).

Files to change:

| File | Change |
| --- | --- |
| `ansible/roles/k3s/defaults/main.yml` | `k3s_cni` (`flannel` \| `cilium`), `k3s_cilium_version: 1.20.5`, `k3s_cilium_kube_proxy_replacement`, `k3s_etcd_expose_metrics` |
| `ansible/roles/k3s/templates/config.yaml.j2` | `flannel-backend`, `disable-network-policy`, `disable-kube-proxy`, `etcd-expose-metrics` |
| `ansible/roles/k3s/templates/cilium.yaml.j2` (new) | the `HelmChart` with the values above |
| `ansible/roles/k3s/tasks/main.yml` | write the manifest, inotify limits, kernel modules list, removal of Flannel leftovers |
| `tests/k3s-cluster.py` (behind `make k3s-cluster-check`) | version pinned, pod range equal in k3s and Cilium, never both CNIs, replacement flag consistent in both files |
| `services/cilium/` (new) and `services/argocd/apps/cilium.yaml` | Hubble UI route, DNS-visibility policy, later policies |
| `services/authentik/blueprints/`, `Makefile` (`AUTHENTIK_FORWARD_AUTH`), `tests/authentik.py` | Hubble UI behind Authentik |
| `ansible/vars/dns.yml` | `hubble.doku-lab.net` → `192.168.0.45` |
| `services/observability/cluster.alloy`, `vmalert.yaml`, `dashboards/` | scrapes, keep-lists, alerts, dashboards (also M4) |
| `services/homepage/config/services.yaml`, `metrics/sources.json` | Hubble card and health probe |
| `docs/decisions/` (new ADR), `docs/architecture/platform.md`, `docs/handoff.md`, a task | the decision, the procedure, the evidence; then `make docs-maps` |

### Components Cilium replaces, and what stays

| Component | Now | With Cilium |
| --- | --- | --- |
| Flannel | VXLAN | **replaced** (step 1) |
| k3s network policy controller | enforces 4 policies | **replaced** (step 1) |
| kube-proxy | iptables | **replaced** (step 2) |
| ServiceLB | host ports for Traefik and one ingest port | stays; LB IPAM (stable) with L2 announcements (**beta** in 1.20) could replace it later — not while beta |
| kube-vip | holds `192.168.0.45` for the API and the ingress | stays: the API address must exist before the CNI does |
| Traefik | ingress, 29 routes, middlewares, Authentik forward auth | stays; Cilium's Gateway API is stable but a migration of every route buys nothing today |
| Network observability | none | **Hubble** |
| Service mesh | none | none needed |

Worth considering later, each as its own measured change: netkit datapath (kernel supports it), WireGuard
node-to-node encryption if a less trusted segment appears, Gateway API if Traefik is ever replaced, BGP only if
the pod range must be routable from the LAN. Not relevant here: Cluster Mesh (one cluster), egress gateway,
bandwidth manager, the mesh's mutual authentication (deprecated in 1.20).

## E. Optimization roadmap

Recommended order; each numbered item can be measured on its own.

1. **Immediate, low risk, no window**
   1. H1: cable and port of `pve-management`, then re-test.
   2. C1 minimum: nightly dumps, etcd snapshot and NFS copy to TrueNAS; H2 snapshot tasks.
   3. M4 and M5 monitoring: control-plane scrapes, thin-pool and SMART series, alerts. (The etcd flag needs a
      rolling k3s restart.)
   4. L9, L10, L12: Authentik persistent connections, PostgreSQL trackers, documentation drift.
2. **Meaningful performance changes** (small approvals each)
   1. M1: Patroni switchover to `pg-01` and failover priorities — after 1.2 exists.
   2. M2: corosync coefficient back to default, after 1.1.
   3. L6: NVMe power-state parameter on `pve-compute` (with the next reboot of that host).
3. **Cilium and networking** (depends on 1.3 for the before/after and on L4/L11)
   1. L4 NIC queues, L11 node preparation and k3s patch release; baseline re-run.
   2. Repository changes and rehearsal.
   3. Step 1 (CNI), validate, re-measure.
   4. Step 2 (kube-proxy replacement), re-measure.
   5. Hubble UI behind Authentik, dashboards, alerts, DNS-visibility policy; first restrictive policies later.
4. **Needs a maintenance window**
   1. `pve-management` reboot: M6 turbo, L1 workstation RAM and iothread (everything on that host stops).
   2. `pve-compute`: M3 airflow, L2 guest resizing, L6 — park the guests on `pve-lab` first.
   3. L3 CPU model and L5 firewall flag: one restart per guest, can ride along with 3.1.
5. **Future hardware or architecture**
   - An NVMe with power-loss protection for `pve-lab` (M1 at the root), then for the other database hosts.
   - A boot SSD and a second disk for the single-disk pools on TrueNAS; capacity for `tank`.
   - A second NIC per host for a dedicated corosync link; 10 GbE for `pve-lab` (it hosts a PostgreSQL member
     and a k3s server on 2.5 GbE); a 10 GbE card for `pve-management` would also retire H1.
   - Proxmox Backup Server (M012).
6. **Unnecessary or unjustified now**
   - Jumbo frames: 10 GbE is reached at MTU 1500 with ≤ 20 % of one core; a flat network with Wi-Fi and
     consumer NICs is the wrong place for a second MTU.
   - RDMA/RoCE: both ConnectX-4 Lx support it, but nothing speaks RDMA, only two hosts have such a card and the
     switch lists no PFC/DCB \[D\].
   - SR-IOV and PCI passthrough of NICs: guests already reach line rate through virtio; it would end portability.
   - Ceph, NVMe over Fabrics, a dedicated storage network: 85 MB of shared files and idle disks.
   - A PostgreSQL connection pooler, hugepages, CPU pinning, NUMA settings (single-node topology), more
     replicas, a service mesh, BIG TCP, bandwidth management.
   - Splitting corosync, storage and guest traffic into VLANs on the same single cable per host: no isolation
     gained without a second link.
7. **Monitoring gaps** (detail for 1.3)

   | Visibility wanted | Today | Proposal (existing components only) |
   | --- | --- | --- |
   | Host and VM performance, steal, pressure | yes (node metrics, PSI) | – |
   | CPU throttling, memory, restarts of pods | yes | – |
   | Control-plane degradation | **no** | scrape etcd, API server, CoreDNS; alerts on fsync p99, leader changes, API errors |
   | Ingress latency and errors | **no** | scrape Traefik's metrics port |
   | Storage latency | partly (`node_disk_*`) | NVMe/SMART wear and temperature via the node exporter textfile collector; thin-pool usage |
   | Hardware failure, thermal throttling | NIC temperature only | CPU throttle counters and SMART critical warnings as alerts |
   | Database performance | connections, replication | keep WAL and checkpoint series; `track_io_timing`; statements |
   | Packet loss, congestion | switch errors and discards | the QNAP agent has 32-bit counters and no egress drops: add TCP retransmit ratio per host (already collected) as an alert — it would have shown H1 |
   | Kubernetes network flows | **no** | Hubble |

## F. Audit limitations

- **Not accessible**: the switch's configuration and buffer counters (no shell; ports 4 and 8 not attributed);
  TrueNAS over SSH (API only: ARC hit ratio, SMART schedule and SMB sessions not read; its 10 GbE link not
  tested); BIOS settings of every host; the inside of guests without SSH from the workstation (`ci-runner-01`,
  both DNS VMs, Home Assistant, the containers: configuration and Proxmox graphs only).
- **Root causes not established** (would need a change): the loss on `pve-management`'s port (H1), the
  retransmit stream on `pve-core` (M2), the VM-path reordering (I2), why turbo is off.
- **Not measured**: an authenticated query round trip and real commit latency over the PostgreSQL address;
  per-statement statistics (extension absent); `pg_test_fsync` on the leader; the effect of NIC queues,
  x86-64-v3, the firewall flag, native routing and kube-proxy replacement — all estimates marked \[I\] until the
  rehearsal and the post-migration run.
- **History is short**: host metrics cover 3.4 days (since the last reboots), guest metrics 13 days.
- **Assumptions to confirm in the rehearsal**: k3s uses the standard CNI directories once Flannel is off;
  ServiceLB host ports and the shared address as an `externalIP` behave the same under the eBPF service
  implementation; the DNS-visibility policy does not change enforcement.
- **Needs approval before it can be tested**: a Patroni switchover or failover, any node reboot or drain, a
  full-pool or failure-injection test, restoring a backup into the live cluster.
- **Side effects of the audit**: 40 rejected-connection lines in the PostgreSQL leader's log from a latency
  probe; nothing else remains.
