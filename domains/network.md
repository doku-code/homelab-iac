---
title: Networking and DNS
description: 'Domain: Addresses, names, routes, the edge proxies and the pod network.'
published: true
tags:
- domain
editor: markdown
---

# Networking and DNS

> Addresses, names, routes, the edge proxies and the pod network. Documents whose front matter names one of: `cilium`, `cni`, `dns`, `edge`, `edge-proxy`, `flannel`, `hubble`, `ingress`, `iperf3`, `keepalived`, `kube-proxy`, `network`, `tls`. [All domains](/domains)

| Document | Type | Status | Summary |
|----------|------|--------|---------|
| [Network and names](/docs/hubs/network-map) | map | current | Which name answers where: the LAN's DNS answers, the shared addresses and the route behind each name. |
| [systemd-resolved 257 - server switching and routing domains](/docs/reference/external/systemd-resolved-257-server-switching-and-routing-domains) | cli-reference | current | How systemd-resolved 257 (Debian 13) picks and switches DNS servers and routes a name to scopes: from the v257.13 man pages and source. |
| [ADR-019 — Cilium is the pod network of the k3s cluster: native routing, kube-proxy replaced, installed by the k3s role](/docs/decisions/adr-019-cilium-is-the-pod-network-of-the-k3s-cluster-native-routing) | decision | accepted | Cilium 1.20 replaces Flannel, k3s' policy controller and kube-proxy on doku-lab; the k3s role owns the chart, Argo CD only what needs a working network |
| [ADR-020: recovery-critical services on their own guests outside k3s, behind an edge proxy pair](/docs/decisions/adr-020-recovery-critical-services-run-on-their-own-guests-outside-k) | decision | accepted | Phase, observability, Forgejo, Authentik and Vaultwarden move to one guest each on Proxmox; an edge proxy pair with a shared address fronts every name outside k3s; Traefik in k3s keeps the names of k… |
| [ADR-026: the VMs outside k3s list the internal DNS pair alone](/docs/decisions/adr-026-guests-route-internal-names-to-the-internal-dns-servers-only) | decision | proposed | Proposed: the VMs outside k3s list the internal DNS pair alone on their link (networkd drop-in); Alertmanager keeps a public entry last. Both DNS guests down: they resolve nothing. |
| [Name resolution on guests](/docs/guides/name-resolution-on-guests) | guide | current | Which resolver list each guest gets, why systemd-resolved stuck on a public resolver, the internal pair as the VMs' only resolvers, the alert, the runbook and the live checklist. |
| [New Proxmox cluster inventory](/docs/investigations/new-proxmox-cluster-inventory) | investigation | current | Authoritative read-only audit of the new doku-lab cluster (pve-management, pve-core, pve-infra, new pve-lab .16): membership, hardware, NVMe, network, guests, capacity, placement. |
| [Performance audit, baseline and Cilium adoption plan (2026-12-01)](/docs/investigations/performance-audit-baseline-and-cilium-adoption-plan-2026-12) | investigation | current | Measured audit of hosts, Proxmox, network, storage, PostgreSQL, k3s and monitoring on 2026-12-01: findings by severity, the performance baseline to compare against, and the plan to replace Flannel wi… |
| [pve-management bootstrap — readiness and implementation plan](/docs/investigations/pve-management-bootstrap) | investigation | current | Readiness, exact API privileges, SSH/TLS/state decisions, proposed VM values and the next step for provisioning mgmt-control-01 on pve-management; nothing applied. |
| [Bursts of full-size frames are lost on the way into the Intel I219 hosts](/docs/issues/bursts-of-full-size-frames-are-lost-on-the-way-into-the-inte) | known-issue | open | pve-management's Intel I219 port loses 3-7 % of back-to-back full-size frames it receives; a new cable changed nothing (2026-12-02); next step another adapter |
| [Infrastructure inventory](/docs/reference/infrastructure-inventory) | reference | current | Devices, cabling, networks, addresses and virtual machines of the homelab, generated from NetBox: change NetBox or services/netbox/inventory.yaml, not this page. |
