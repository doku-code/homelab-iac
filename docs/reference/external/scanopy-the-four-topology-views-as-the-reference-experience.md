---
title: Scanopy — the four topology views as the reference experience
description: Scanopy (AGPL-3.0, daemon plus server) draws L2, L3, workloads and applications from one scan; links only from neighbour evidence; read as the target experience, not deployed.
published: true
tags:
- library-reference
- current
- reference
- external
- observability
- network
- topology
editor: markdown
date: '2026-12-11T00:00:00.000Z'
dateCreated: '2026-12-11T00:00:00.000Z'
---

# Scanopy — the four topology views as the reference experience

> **ID:** REF-scanopy-the-four-topology-views-as-the-reference-experience · **Type:** library-reference · **Status:** current · **Updated:** 2026-12-11 · **Source:** Homelab/homelab-iac · commit [419cf055126d](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/419cf055126dad44ecd77d435ee59737588351a8/docs/reference/external/scanopy-the-four-topology-views-as-the-reference-experience.md) · `docs/reference/external/scanopy-the-four-topology-views-as-the-reference-experience.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/scanopy-the-four-topology-views-as-the-reference-experience.md)

## Purpose

The operator wants "the functionality and visual experience of Scanopy's infrastructure topology, but integrated
naturally into Grafana" (work package #425). This page records what that experience consists of, so the
[design](/docs/architecture/topology-in-grafana) can match it view by view. Scanopy itself is not deployed and not
embedded ("not … the Scanopy website in an iframe").

## Usage in this project

None: the reference for the four views, their grouping and their evidence rules.

## Key APIs

What it is \[verified: README, LICENSE\]: a server, a UI and a scanning daemon; Community Edition AGPL-3.0, a
commercial edition besides. "A single daemon scans on a schedule and produces four views from each scan: L2
(physical), L3 (logical), workloads, and applications." Integrations: Docker, Podman, Proxmox VE, libvirt, SNMP,
SSH, gNMI, UniFi and others. It has its own database (PostgreSQL migrations under `backend/migrations`).

The four views ([topology documentation](https://scanopy.net/docs/topology/), read 2026-12-11) \[verified:
documentation\]:

| View | What it draws | Grouping |
|---|---|---|
| L2 Physical | "which device connects to which port on which switch", from LLDP and CDP neighbour data (SNMP, gNMI, or a controller's API); "a link reported from both ends is recognized as one cable"; link colour by speed band (under 100 Mb/s, 1, 10, 25+ Gb/s), mismatched speeds in both colours, unknown speed grey | devices are containers, ports are nodes |
| L3 Logical (default) | each host inside every subnet where it has an address; a host with several addresses bridges subnets | subnets as containers; optional container bridges |
| Workloads | hosts contain hypervisors, hypervisors contain VMs, VMs or hosts contain container runtimes and containers; **no connection lines** | nesting only |
| Applications | services grouped by an application tag, dependencies as connections ("Request Path", "Hub and Spoke") that a person marks; generic services (SSH, NTP, DHCP) hidden by default | application containers, "Ungrouped" |

Behaviour worth copying \[verified: documentation\]:

- **Evidence only**: "Devices that report no neighbor data from SNMP, gNMI, or a controller do not appear in L2
  Physical"; links are not guessed.
- **Stable layout during a scan**: "the Live view keeps its layout during a scan and offers a 'Refresh' button".
- **Staleness**: a filter marks entities discovery has not seen within the site's window (Current / Stale).
- **Filters fade, not remove** non-matching elements (by staleness, service category, virtualization type); tag
  filters per perspective.
- Application dependencies are **declared by a person**, not inferred from traffic.

## Gotchas

- The documentation describes no per-link confidence score; this project adds one (confirmed, observed, declared,
  inferred, unknown) because its sources differ in strength.
- Scanopy's discovery scans subnets actively from its daemon (ports, service fingerprints); the operator's directive
  forbids scanning every reachable subnet. Only its presentation is the reference.
- Whether node positions are persisted is not stated in the documentation \[unverified\].

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-11 | Shallow clone of `main` (commit `0b6e79db`); read `README.md`, `LICENSE.md`, the list of `backend/src/server/topology` and topology migrations | As above |
| 2026-12-11 | Read <https://scanopy.net/docs/topology/> | The four views, grouping rules, evidence rule, staleness filter, speed legend |
