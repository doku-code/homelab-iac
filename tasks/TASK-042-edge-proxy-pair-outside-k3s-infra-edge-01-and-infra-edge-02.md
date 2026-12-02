---
id: TASK-042
title: "Edge proxy pair outside k3s: infra-edge-01 and infra-edge-02 with a shared address"
summary: Two unprivileged containers running Traefik behind a keepalived address front every name whose backend is outside k3s (ADR-020).
type: task
status: in-progress
priority: high
milestone: M015
created: 2026-12-01
updated: 2026-12-01
tags: [edge, traefik, keepalived, dns, recovery]
depends_on: []
related: []
related_decisions: [ADR-020, ADR-011, ADR-017]
related_implementations: [terraform/stacks/edge/main.tf, terraform/stacks/edge/variables.tf, terraform/stacks/edge/outputs.tf, ansible/roles/edge_proxy/tasks/main.yml, ansible/roles/edge_proxy/templates/sites.yml.j2, ansible/roles/edge_proxy/templates/traefik.yml.j2, ansible/roles/edge_proxy/templates/keepalived.conf.j2, ansible/roles/edge_proxy/templates/firewall.nft.j2, ansible/playbooks/configure-edge.yml, ansible/vars/edge.yml, ansible/vars/dns.yml, scripts/edge-status.py, services/observability/cluster.alloy, services/observability/vmalert.yaml, services/netbox/inventory.yaml, Makefile]
related_tests: [tests/edge.py, terraform/stacks/edge/tests/edge.tftest.hcl, tests/dns.py, tests/observability.py, tests/netbox.py]
tests_justification: ""
verification_commands: [make edge-check, make dns-check, make observability-check, make netbox-check, make edge-status]
evidence: []
---

# Edge proxy pair outside k3s: infra-edge-01 and infra-edge-02 with a shared address

## Goal

Every name whose backend is outside k3s is served by two small containers outside the cluster, behind one shared
address, so that Git, the Proxmox hosts, the NAS, the router, the switch and the media services answer while the
cluster is down ([ADR-020](../docs/decisions/ADR-020-recovery-critical-services-run-on-their-own-guests-outside-k.md)).
It is also the front door the next guests of [M015](../milestones/M015-recovery-critical-services-outside-k3s.md) will use.

## Context

- Operator's word, 2026-12-01: the design of ADR-020 confirmed, "Start the edge pair", addresses `.72`, `.73`
  and the shared `.21` agreed.
- What exists:

  | | |
  | --- | --- |
  | `infra-edge-01` | container 372 on `pve-infra`, `192.168.0.72`, holds the shared address when both answer |
  | `infra-edge-02` | container 373 on `pve-core`, `192.168.0.73`, standby |
  | shared address | `192.168.0.21`, moved by keepalived (unicast, router id 21) |
  | proxy | Traefik 3.7.20 as a plain binary, checksum pinned; routes from `ansible/vars/edge.yml` |
  | certificate | `*.doku-lab.net` from Let's Encrypt by DNS-01, one copy obtained by each container; the Cloudflare token is the one of the store path `/ingress` |

- One front door per name: `tests/edge.py` fails when the names DNS answers with the shared address and the
  sites of `ansible/vars/edge.yml` differ, or when a site points at a cluster address.
- No web interface of its own (Traefik's dashboard is off), so no Authentik application.
- Operations: the Makefile section "Edge proxy pair". Adding a name: one line in `ansible/vars/edge.yml`, its
  answer in `ansible/vars/dns.yml`, `make edge-configure`, `make dns-configure`.

## Acceptance criteria

- [x] Two unprivileged containers on two Proxmox nodes from an OpenTofu root, configured by one Ansible role.
- [x] Each serves the wildcard certificate; the shared address is held by exactly one.
- [x] The names outside k3s answer through the edge as they did through the cluster, then DNS answers them with
      the shared address on both resolvers.
- [x] Failover measured: the proxy stopped on the primary, and the primary container restarted.
- [x] Argo CD still reads Git, and the public tunnel still reaches Git, through the edge.
- [x] Offline tests in `make edge-check`, in the validation workflow and in the harness verification commands.
- [x] Metrics, probes and three alerts live in VictoriaMetrics.
- [x] The two containers, their role and range and the shared address in NetBox.
- [ ] `homeassistant.doku-lab.net` moved: Home Assistant answers HTTP 400 to a proxy it does not trust; an
      administrator adds `192.168.0.72` and `192.168.0.73` in its settings first
      ([guide](../docs/guides/home-assistant-the-vm-first-sign-in-devices-backups-and-rest.md)).
- [ ] The idle routes of the moved names removed from `services/ingress/legacy-routes.yaml`,
      `services/ingress/proxmox-routes.yaml` and `services/media/access.yaml` and pruned in the cluster, after
      a few days of use. Until then they are the way back: give a name the answer `192.168.0.45` again.
- [ ] `media.doku-lab.net` moved, with Authentik (its access check).
- [ ] Decision on a second connector of the public tunnel on the edge pair: today the connector runs in k3s,
      so public access to Git and the cloud still needs the cluster.

## Verification

```
make edge-check && make dns-check && make observability-check && make netbox-check
make edge-status
```

## Tests

| Test file | Covers | Command | Result |
|-----------|--------|---------|--------|
| `terraform/stacks/edge/tests/edge.tftest.hcl` | two containers on two nodes without the Proxmox firewall bridge, own template copy, priorities, refusals (one node, cluster address, old environment) | `make edge-check` | PASS 2026-12-01, 4 runs |
| `tests/edge.py` | release pinned, sites and DNS answers agree, no site forwards to the cluster, routes and backend certificate checks, certificate by DNS-01 without an e-mail address, token never in Git, firewall, keepalived, one container at a time, Make guards | `make edge-check` | PASS 2026-12-01 |
| `tests/dns.py` | the moved names answer the shared address, k3s names the cluster's, no undeclared answer | `make dns-check` | PASS 2026-12-01 |
| `tests/observability.py` | scrape of both containers, three probes, three alerts | `make observability-check` | PASS 2026-12-01 |
| `tests/netbox.py` | role, range, root and inventory group of the edge | `make netbox-check` | PASS 2026-12-01 |

## Evidence

| Check | Result | Reference (commit / output / doc) | Date |
|-------|--------|-----------------------------------|------|
| Plan | `Plan: 4 to add, 0 to change, 0 to destroy` (two containers, one template copy per node) | `make edge-plan` | 2026-12-01 |
| Apply | `Apply complete! Resources: 4 added, 0 changed, 0 destroyed`; host keys pinned by two channels | `make edge-apply`, `make edge-hostkeys` | 2026-12-01 |
| Configuration | first run `changed=21` on each container, certificate issued in about 20 s each; a run after a one-line route change: `changed=1`, no restart | `make edge-configure` | 2026-12-01 |
| Status | both Traefik 3.7.20, certificate until 2027-03-01, shared address held by `infra-edge-01` | `make edge-status` | 2026-12-01 |
| Same answers | 16 names: the same HTTP status through the cluster, the shared address and each container; `pbs` and `dropper` (backends off) now answer 502 at once instead of timing out | `curl --resolve` | 2026-12-01 |
| Home Assistant | HTTP 400 through the edge (untrusted proxy), 200 through the cluster: left on the cluster | `curl --resolve` | 2026-12-01 |
| Failover, proxy stopped on the primary | the standby held the address; requests failed for 5.9 s (health check every 2 s); the address went back without a failed request. The check now runs every second | 90 requests at 0.4 s | 2026-12-01 |
| Failover, primary container restarted | 150 requests at 0.4 s, none failed; proxy, keepalived and firewall active after the restart | `pct reboot 372` | 2026-12-01 |
| DNS | `changed=4` on both resolvers; `.20`, `.70` and `.71` answer `.21` for the moved names and `.45` for the k3s names | `make dns-configure`, `dig` | 2026-12-01 |
| After the switch | every published name answers as before, 16 of them from `.21`; Argo CD's repository server resolves Git to `.21` and reads it, 11 applications Synced and Healthy; Git through the public tunnel: HTTP 200 | `curl`, `kubectl`, `git ls-remote` | 2026-12-01 |
| Monitoring | `up{job="edge"}` 1 for both containers, the three probes succeed, certificates end in 89.9 days on both; `EdgeDown`, `EdgeNotRedundant`, `EdgeCertificateExpiring` loaded and healthy, nothing firing | VictoriaMetrics, vmalert, after `89e86ce` | 2026-12-01 |
| NetBox | first run refused: the new ranges overlapped the old `.70-.79` (ranges were matched by both ends); now matched by their first address, so the old range is shortened. `applied: 8 to create, 21 to update, nothing deleted`, second plan empty | `netbox-autosync`, `make netbox-plan` | 2026-12-01 |
| Map generator | `make wiki-check` failed since the Hubble source joined the `ingress` application (the first folder in alphabetical order described it); it now prefers the application's own folder | `make wiki-check` PASS | 2026-12-01 |

## Completion summary

Remaining: the operator adds `192.168.0.72` and `192.168.0.73` to Home Assistant's trusted proxies, then `homeassistant` moves
(two lines, in `ansible/vars/edge.yml` and `ansible/vars/dns.yml`); remove and prune the idle k3s routes after a
few days; decide on a tunnel connector on the edge; `media` moves with Authentik.
