---
title: Bursts of full-size frames are lost on the way into the Intel I219 hosts
description: pve-management's Intel I219 port loses 3-7 % of back-to-back full-size frames it receives; a new cable changed nothing (2026-12-02); next step another adapter
published: true
tags:
- known-issue
- open
- issue
- network
- proxmox
editor: markdown
date: '2026-12-15T00:00:00.000Z'
dateCreated: '2026-11-21T00:00:00.000Z'
---

# Bursts of full-size frames are lost on the way into the Intel I219 hosts

> **ID:** ISSUE-bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte · **Type:** known-issue · **Status:** open · **Updated:** 2026-12-15 · **Source:** Homelab/homelab-iac · commit [60757def407c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/60757def407c9a28a974b3b62aca2e015d6e7564/docs/issues/bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte.md) · `docs/issues/bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/issues/bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte.md)

## Description

Found on 2026-11-21 while copying guests from the old host: a transfer into `pve-core` ran at 3 to 6 MB/s.
The sender and its cable were not the cause. `pve-core` (192.168.0.11) and `pve-management` (192.168.0.10),
the two hosts with an Intel I219-LM port (driver `e1000e`, 1 Gbit/s on the switch's RJ45 ports 8 and 5), lose
part of what they **receive** when full-size frames arrive back to back. What they send arrives intact.

Measured with raw TCP (8 s, idle network, the sender's own retransmission count) and with numbered UDP bursts:

| From → to | TCP | Retransmitted |
|---|---|---|
| old host (10 Gbit/s) → new `pve-lab` (2.5 Gbit/s) | 2356 Mbit/s | 0 % |
| old host → `pve-core` | 20 Mbit/s | 9.4 % |
| old host → `pve-management` | 29 Mbit/s | 6.7 % |
| new `pve-lab` → `pve-core` | 17 Mbit/s | 10.1 % |
| new `pve-lab` → `pve-infra` (1 Gbit/s, Realtek) | 934 Mbit/s | 0.06 % |
| `pve-infra` → `pve-core` | 181 Mbit/s | 2.7 % |
| `pve-management` → `pve-core` | 384 Mbit/s | 0.3 % |
| `pve-core` → any host | about 935 Mbit/s | 0 % |

- In a burst of 1400-byte datagrams the first frame always arrives, the second is lost 20 to 30 % of the time
  from a faster sender, and every later position loses 3 to 5 %, whatever the length of the burst: not a
  buffer that overflows.
- With 15 µs between frames, or with 200- and 600-byte frames, nothing is lost. A flood ping loses nothing.
- A capture on `nic0` of `pve-core` sees exactly the frames the application receives: the missing ones never
  reach the driver. The port counts no CRC error, no missed frame, no drop; the kernel counts none either.
- `pve-infra`, at the same speed on the same kind of switch port, receives the same bursts intact: the switch
  copes with the difference of speed.
- The driver's `disable-k1` flag (`ethtool --set-priv-flags nic0 disable-k1 on`) lowers the loss from about
  4.2 % to 3.0 % and the loss of the second frame from about 25 % to 10 %: the port's receive path is involved,
  but K1 is not the whole cause. Keeping the processors out of their sleep states changes nothing.

The operator updated the switch's firmware on 2026-11-22 (and gave it 192.168.0.3): measured again, the loss is
still there (2.5 % into `pve-core` with `disable-k1`, 3.7 % into `pve-management` without; 46 and 20 Mbit/s of TCP
from the new `pve-lab`).

**The switch is not dropping them.** Since 2026-11-22 its port counters can be read (SNMPv3). Around one burst
test of 30 725 frames from the new `pve-lab` to `pve-core`, port 8 of the switch sent 33 066 frames (the test plus
other traffic) and counted no discard and no error; the capture on `pve-core` saw 29 935 of the test's frames.
About 790 frames left the switch and never reached the driver: they are lost in the receive path of the I219
port (or on the wire without damaging the frame, which the absence of any CRC error makes unlikely). Since
its restart the switch has counted no error and no discard on any port.

**A new patch cable changed nothing (2026-12-02).** The operator replaced the cable between the patch panel and
switch port 5 (`pve-management`). The same test as the audit of 2026-12-01 (iperf3 from `pve-core`, 10 s each):

| Into `pve-management` | Before (2026-12-01) | After the new cable |
|---|---|---|
| TCP, one stream | 0.03 Gbit/s, 1,798 retransmits | 0.03 Gbit/s, 1,849 retransmits |
| TCP, four streams | 0.34 Gbit/s | 0.22 Gbit/s, 8,694 retransmits |
| UDP 500 / 900 Mbit/s | 7.2 % / 2.5 % lost | 7.5 % / 2.7 % lost |
| UDP 100 Mbit/s | 0.01 % | 0.001 % |
| Out of the host: TCP / UDP 900 Mbit/s | 0.93 Gbit/s, 0 retransmits / 0 % | same |

The NIC still counts no CRC, missed or receive error over the 1.57 million frames of the run. With the cable, the
switch's port and its firmware ruled out, and `disable-k1`, EEE off, a link renegotiation and a 4096-entry
receive ring already tried without effect (audit of 2026-12-01), what is left is the I219 port itself. `pve-core`,
which had the same port and the same symptom, no longer shows it since it uses its SFP+ adapter.

## Impact

Everything received by guests and services on those two hosts from a faster or burstier sender: `storage-01`
and `pg-01` on `pve-core` (volumes and database of the k3s workloads on the other nodes), `k3s-server-02`, the
workstation VM, `mgmt-secrets-01` (Phase), `mgmt-vault-01` (Vaultwarden) and `k3s-server-01` on `pve-management`
(since 2026-12-14/15; `ts-router-02`, `infra-observability-01` and `home-assistant-01` moved from it to `pve-infra` on
2026-12-14, WP #594), guest migrations and backups into either host. Throughput collapses rather than connections
failing, so nothing reports an error. While this is open, `k3s-server-01` is labelled `buffer`
(`services/scheduling/placement.yaml`): no application workload prefers it, they prefer `k3s-server-02`; it remains an
etcd member and still runs the system pods.

## Workaround

- Bulk copies into these hosts: several TCP connections in parallel (each is slowed independently). The guest
  copies of 2026-11-21 went from 5 to 45 MB/s over twelve SSH sessions.
- `disable-k1` is on at `pve-core` since 2026-11-21 (not persistent: a reboot or a link reset by the driver
  puts it back). It helps a little.

## Resolution plan

Open, the operator decides. Since 2026-12-02 the recommended step is the third one: give `pve-management` another
network adapter (a 2.5 GbE PCIe or USB adapter with a Realtek RTL8125/8156 or Intel i226 chip, like the one in
`pve-lab`, which receives 2.3 Gbit/s without loss), move `vmbr0` onto it, keep the I219 unplugged or for
corosync only. Moving the cable to another switch port is cheap and still possible, but the switch is cleared by
its counters. In order of cost:

1. Done: the switch's counters clear it (see above); its port settings (flow control, energy saving) are still
   worth a look in its interface. The firmware update of 2026-11-22 changed nothing. The switch can serve its counters over SNMP
   (v2c or v3) once the operator enables it; a read-only account for it belongs in the secret store.
2. On the hosts, with the operator's approval for each: the driver's large-frame receive settings (raising the
   MTU of `nic0` makes `e1000e` reconfigure the PHY's receive buffer and turn K1 off), then a newer kernel.
3. Another network port for the two hosts (a 2.5 Gbit/s Realtek adapter like the one in the new `pve-lab`,
   which receives 2.3 Gbit/s without loss).

Whatever works is then made permanent through Ansible and recorded here.
